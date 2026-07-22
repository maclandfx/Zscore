"""系统健康检查模块 (Part A: A1-A4)"""

import sys
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from loguru import logger
import pandas as pd

# 项目根目录处理
project_root = Path(__file__).parent.parent.parent.absolute()
src_path = project_root / 'src'
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

from cache_manager import DataCacheManager
from utils import load_config, _get_last_trade_date


class HealthChecker:
    """系统健康检查器"""

    # 需要检查的数据表 (英文表名 -> 中文显示)
    TABLES = [
        'sw_daily',
        'ths_daily',
        'index_daily',
        'moneyflow_daily',
        'sector_stocks',
        'stock_daily',
        'sector_flow_daily',
        'ffc_daily',
        'margin_daily',
    ]

    # 表名中文翻译
    TABLE_NAMES = {
        'sw_daily': '申万行业日线',
        'ths_daily': '同花顺概念日线',
        'index_daily': '指数日线',
        'moneyflow_daily': '个股资金流向',
        'sector_stocks': '板块成分股',
        'stock_daily': '股票日线',
        'sector_flow_daily': '板块资金流向',
        'ffc_daily': 'FFC四因子',
        'margin_daily': '板块两融数据',
    }

    def __init__(self, config: dict = None):
        self.config = config or load_config()
        self.cache = DataCacheManager()

    def check(self, target_date: str = None) -> dict:
        """
        执行完整健康检查

        Returns:
            {
                'freshness': [...],      # A1 数据新鲜度列表
                'task_status': {...},    # A2 定时任务状态
                'zscore_quality': {...}, # A3 Z-Score质量
                'anomalies': [...],      # A4 异常列表
                'overall_status': str,   # 'healthy'|'warning'|'critical'
            }
        """
        if target_date is None:
            target_date = _get_last_trade_date()

        logger.info(f"健康检查: target_date={target_date}")

        freshness = self._check_freshness(target_date)
        task_status = self._check_task_status()
        zscore_quality = self._check_zscore_quality(target_date)
        anomalies = self._detect_anomalies(freshness, zscore_quality, task_status)

        overall = self._judge_overall(freshness, anomalies)

        result = {
            'freshness': freshness,
            'task_status': task_status,
            'zscore_quality': zscore_quality,
            'anomalies': anomalies,
            'overall_status': overall,
            'target_date': target_date,
        }

        # 推送告警通知（如有配置webhook）
        if overall in ('warning', 'critical'):
            try:
                from alert_manager import AlertManager
                from utils import load_config
                alert_cfg = load_config().get('alert', {})
                am = AlertManager(alert_cfg)
                am.send_health_alert(result)
            except Exception:
                pass  # 告警失败不阻塞主流程

        return result

    def _check_freshness(self, target_date: str) -> List[dict]:
        """A1: 检查数据新鲜度"""
        import sqlite3
        results = []
        # 直接查库获取真实数据，不依赖可能过期的元数据
        try:
            conn = sqlite3.connect(str(self.cache.db_path), timeout=30.0)
            conn.execute('PRAGMA busy_timeout=30000')
        except Exception as e:
            logger.error(f"无法连接数据库: {e}")
            return results

        for table in self.TABLES:
            # 查真实记录数
            try:
                count_row = conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()
                record_count = count_row[0] if count_row else 0
            except Exception:
                record_count = 0

            # 查真实最新日期
            latest = None
            try:
                date_row = conn.execute(f'SELECT MAX(trade_date) FROM {table}').fetchone()
                if date_row and date_row[0] is not None:
                    latest = str(date_row[0])
            except Exception:
                # 表无 trade_date 列（如 sector_stocks）
                pass

            # sector_stocks 是成分股映射表，没有时间列，特殊处理
            if table == 'sector_stocks':
                status = 'green' if record_count > 0 else 'red'
            else:
                status = self._judge_freshness(latest, target_date)

            results.append({
                'table': table,
                'table_cn': self.TABLE_NAMES.get(table, table),
                'latest_date': latest,
                'target_date': target_date,
                'status': status,
                'record_count': record_count,
            })

        try:
            conn.close()
        except Exception:
            pass
        return results

    def _judge_freshness(self, latest: Optional[str], target: str) -> str:
        """判断新鲜度状态"""
        if latest is None:
            return 'red'
        try:
            latest_dt = datetime.strptime(latest, '%Y%m%d')
            target_dt = datetime.strptime(target, '%Y%m%d')
            diff = (target_dt - latest_dt).days
            if diff <= 0:
                return 'green'
            elif diff <= 2:
                return 'yellow'
            else:
                return 'red'
        except Exception:
            return 'red'

    def _check_task_status(self) -> dict:
        """A2: 检查定时任务状态（简化版，读取日志或元数据推断）"""
        # 从元数据推断daily_update最后执行时间
        meta = self.cache.metadata.get('ffc_daily', {})
        last_update = meta.get('last_update')
        status = 'unknown'
        message = '无法确定定时任务状态'

        if last_update:
            try:
                lu = datetime.fromisoformat(last_update)
                hours_ago = (datetime.now() - lu).total_seconds() / 3600
                if hours_ago < 24:
                    status = 'success'
                    message = f"最近更新在 {hours_ago:.1f} 小时前"
                elif hours_ago < 48:
                    status = 'warning'
                    message = f"最近更新在 {hours_ago:.1f} 小时前，可能未执行昨日更新"
                else:
                    status = 'error'
                    message = f"最近更新在 {hours_ago:.1f} 小时前，定时任务可能已停止"
            except Exception:
                pass

        return {'status': status, 'message': message, 'last_update': last_update}

    def _check_zscore_quality(self, target_date: str) -> dict:
        """A3: 检查Z-Score数据质量"""
        quality = {}
        try:
            # 尝试读取最新Z-Score CSV
            zscore_path = project_root / 'data' / 'processed' / f'zscore_data_{target_date}.csv'
            if zscore_path.exists():
                df = pd.read_csv(zscore_path)
                for col in ['z_price', 'z_flow', 'z_vol', 'z_turnover', 'z_composite']:
                    if col in df.columns:
                        valid = df[col].notna().sum()
                        total = len(df)
                        rate = valid / total if total > 0 else 0
                        quality[col] = {
                            'available_rate': rate,
                            'valid_count': valid,
                            'total_count': total,
                            'status': 'green' if rate > 0.9 else 'yellow' if rate > 0.5 else 'red',
                        }
                    else:
                        quality[col] = {'available_rate': 0, 'status': 'red', 'note': '列不存在'}
            else:
                quality['note'] = f'Z-Score文件不存在: {zscore_path.name}'
        except Exception as e:
            quality['error'] = str(e)
        return quality

    # 各数据表的问题根因诊断表
    _ROOT_CAUSE_MAP = {
        'sw_daily': {
            'red': '申万行业日线数据严重滞后。原因：daily_update.py Step1（行业行情更新）可能未执行或执行失败，也可能Tushare API当日无数据（非交易日）。',
            'yellow': '申万行业日线数据滞后1-2天。原因：可能是Tushare API当天返回数据不全，或上个交易日收盘后更新未触发。',
        },
        'ths_daily': {
            'red': '同花顺概念日线数据严重滞后。原因：daily_update.py Step2（概念行情更新）可能未执行或执行失败，Tushare ths_daily接口可能当日无数据。',
            'yellow': '同花顺概念日线数据滞后1-2天。原因：可能是Tushare API当天返回数据不全，或概念板块数据源更新延迟。',
        },
        'index_daily': {
            'red': '指数日线数据严重滞后。原因：daily_update.py Step3（指数行情更新）可能未执行或执行失败，index_daily表可能被清空后未回填。',
            'yellow': '指数日线数据滞后1-2天。原因：可能是Tushare API当天返回数据不全。',
        },
        'moneyflow_daily': {
            'red': '个股资金流向数据严重滞后。原因：daily_update.py Step4（个股资金流向更新）可能未执行或执行失败，AKShare/东方财富push2 API可能被防火墙阻止。',
            'yellow': '个股资金流向数据滞后1-2天。原因：AKShare/东方财富push2 API当日不可用（如防火墙阻止、代理配置问题），需检查网络连通性。',
        },
        'sector_stocks': {
            'red': '板块成分股映射表为空。原因：daily_update.py Step5（板块成分股更新）可能未执行，或必盈数据API（hszg/list -> hszg/gg/）不可用。',
            'yellow': '板块成分股数据异常。原因：必盈数据API可能部分返回空值，或数据格式不兼容。',
        },
        'stock_daily': {
            'red': '股票日线数据严重滞后。原因：daily_update.py Step6（个股行情更新）可能未执行或执行失败，Tushare API可能当日无数据。',
            'yellow': '股票日线数据滞后1-2天。原因：Tushare API当日返回数据不全，或stock_daily表增量更新逻辑异常。',
        },
        'sector_flow_daily': {
            'red': '板块资金流向数据严重滞后。原因：daily_update.py Step7（板块资金流向更新）可能未执行，或所有实时数据源（东财push2、AKShare、必盈API）全部不可用。',
            'yellow': '板块资金流向数据滞后1-2天。原因：实时数据源（东财push2、AKShare、必盈API）当日不可用，需等待数据源恢复或手动通过Tushare MCP moneyflow_ind_dc补充。',
        },
        'ffc_daily': {
            'red': 'FFC四因子数据严重滞后。原因：daily_update.py Step8（FFC因子计算）可能未执行，或依赖的sector_flow_daily数据缺失导致FFC无法计算。',
            'yellow': 'FFC四因子数据滞后1-2天。原因：FFC计算依赖sector_flow_daily的net_inflow字段，该字段数据缺失时FFC无法正确合成。',
        },
        'margin_daily': {
            'red': '板块两融数据严重滞后。原因：daily_update.py Step3.7（两融数据更新）可能未执行，或Tushare margin_detail接口异常。',
            'yellow': '板块两融数据滞后1-2天。原因：Tushare接口可能暂时不可用。',
        },
    }

    # 各数据表的修复方向
    _FIX_MAP = {
        'sw_daily': '在TRAE控制台手动触发"板块热度-每日盘后更新"定时任务，或执行：python scripts/daily_update.py --step 1',
        'ths_daily': '在TRAE控制台手动触发"板块热度-每日盘后更新"定时任务，或执行：python scripts/daily_update.py --step 2',
        'index_daily': '在TRAE控制台手动触发"板块热度-每日盘后更新"定时任务，或执行：python scripts/daily_update.py --step 3',
        'moneyflow_daily': '检查AKShare/东方财富push2 API可用性，尝试用requests.Session(trust_env=False)绕过代理直连，或执行：python scripts/daily_update.py --step 4',
        'sector_stocks': '检查必盈数据API（B2723901-A91B-4041-A1FE-38F9D579AC2C）是否可用，或执行：python scripts/daily_update.py --step 5',
        'stock_daily': '在TRAE控制台手动触发"板块热度-每日盘后更新"定时任务，或执行：python scripts/daily_update.py --step 6',
        'sector_flow_daily': '使用Tushare MCP moneyflow_ind_dc接口手动补充数据，或等待数据源恢复后执行：python scripts/daily_update.py --step 7',
        'ffc_daily': '先确保sector_flow_daily数据更新到最新，然后执行：python scripts/daily_update.py --step 8',
        'margin_daily': '执行：python scripts/daily_update.py（Step3.7会自动更新两融数据）',
    }

    def _detect_anomalies(self, freshness: list, zscore_quality: dict,
                          task_status: dict) -> List[dict]:
        """A4: 检测异常"""
        anomalies = []

        # 数据滞后异常
        for item in freshness:
            table = item['table']
            table_cn = item.get('table_cn', table)
            if item['status'] == 'red':
                root_cause = self._ROOT_CAUSE_MAP.get(table, {}).get('red',
                    f"最新日期 {item['latest_date']}，目标 {item['target_date']}")
                fix = self._FIX_MAP.get(table, '检查 daily_update.py 是否正常执行，或手动触发更新')
                anomalies.append({
                    'severity': 'high',
                    'description': f"{table_cn}（{table}）数据严重滞后",
                    'table': table,
                    'root_cause': root_cause,
                    'fix': fix,
                })
            elif item['status'] == 'yellow':
                root_cause = self._ROOT_CAUSE_MAP.get(table, {}).get('yellow',
                    "可能是实时数据源不可用导致")
                fix = self._FIX_MAP.get(table, '检查数据源可用性，或等待下一个更新周期')
                anomalies.append({
                    'severity': 'medium',
                    'description': f"{table_cn}（{table}）数据滞后1-2天",
                    'table': table,
                    'root_cause': root_cause,
                    'fix': fix,
                })

        # 任务状态异常
        if task_status.get('status') == 'error':
            anomalies.append({
                'severity': 'high',
                'description': "定时任务可能已停止",
                'table': 'cron_task',
                'root_cause': task_status.get('message', ''),
                'fix': "检查 TRAE Scheduler 任务状态，手动触发 daily_update",
            })

        # Z-Score质量异常
        zscore_dim_names = {
            'z_price': '价格维度(z_price)',
            'z_flow': '资金流维度(z_flow)',
            'z_vol': '成交量维度(z_vol)',
            'z_turnover': '换手率维度(z_turnover)',
            'z_composite': '综合维度(z_composite)',
        }
        zscore_root_cause = {
            'z_flow': '资金流维度Z-Score计算依赖 sector_flow_daily 表中的 main_net 字段，该字段数据缺失导致 z_flow 无法计算。原因：sector_flow_daily 数据不完整，或 flow_predictor 未正确传递 flow_df 参数。',
            'z_turnover': '换手率维度Z-Score计算依赖 stock_daily 表中的换手率数据，当前系统未配置换手率数据源，导致 z_turnover 始终为0%。需要新增换手率数据采集逻辑。',
            'z_vol': '成交量维度Z-Score可用率偏低，可能原因是部分板块的成交量数据在数据库中缺失或被过滤。',
            'z_price': '价格维度Z-Score可用率偏低，可能原因是 sw_daily/ths_daily 数据中部分板块的行情数据缺失。',
        }
        zscore_fix = {
            'z_flow': '通过Tushare MCP moneyflow_ind_dc接口手动补充sector_flow_daily数据，确保scheduler.py Step2.5正确获取flow_df并传递给compute_all_zscores()。',
            'z_turnover': '在daily_update.py中新增换手率数据采集步骤，或从stock_daily表的turnover字段计算。当前暂无可用数据源，该维度暂时不可用。',
            'z_vol': '检查stock_daily/ths_daily数据中vol字段的完整性，确保daily_update.py正确更新各板块的成交量数据。',
            'z_price': '检查sw_daily/ths_daily数据中close/open字段的完整性，确保daily_update.py Step1和Step2正确执行。',
        }
        for dim, info in zscore_quality.items():
            dim_cn = zscore_dim_names.get(dim, dim)
            if isinstance(info, dict) and info.get('status') == 'red':
                cause = zscore_root_cause.get(dim, f"缺少对应数据源")
                repair = zscore_fix.get(dim, '检查对应数据表')
                anomalies.append({
                    'severity': 'low',
                    'description': f"{dim_cn} 可用率过低 ({info.get('available_rate', 0):.0%})",
                    'table': f'zscore_{dim}',
                    'root_cause': cause,
                    'fix': repair,
                })
            elif isinstance(info, dict) and info.get('status') == 'yellow':
                cause = zscore_root_cause.get(dim, f"数据部分缺失")
                repair = zscore_fix.get(dim, '检查对应数据表')
                anomalies.append({
                    'severity': 'low',
                    'description': f"{dim_cn} 可用率偏低 ({info.get('available_rate', 0):.0%})",
                    'table': f'zscore_{dim}',
                    'root_cause': cause,
                    'fix': repair,
                })

        return anomalies

    def _judge_overall(self, freshness: list, anomalies: list) -> str:
        """判断整体健康状态"""
        red_count = sum(1 for f in freshness if f['status'] == 'red')
        high_anomalies = sum(1 for a in anomalies if a['severity'] == 'high')

        if red_count >= 3 or high_anomalies >= 2:
            return 'critical'
        elif red_count >= 1 or high_anomalies >= 1:
            return 'warning'
        return 'healthy'
