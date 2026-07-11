"""
本地数据缓存管理器
支持SQLite持久化存储和增量更新
"""

import sqlite3
import json
import pandas as pd
from pathlib import Path
from datetime import datetime
from typing import Optional, List, Tuple
from loguru import logger
import threading
from contextlib import contextmanager


class DataCacheManager:
    """数据缓存管理器（支持连接池和线程安全）"""

    def __init__(self, db_path: str = None, project_root: str = None):
        if db_path is None:
            root = Path(project_root) if project_root else Path(__file__).parent.parent
            orig_db = root / "data" / "cache" / "sector_cache.db"

            # 使用纯英文路径避免Streamlit进程中SQLite中文路径bug
            eng_paths = [
                Path(r"c:\Users\Admin\stock_cache\data\cache\sector_cache.db"),
                Path(r"c:\temp\sector_cache.db"),
                Path(r"c:\stock_cache\data\cache\sector_cache.db"),
            ]
            found = False
            for p in eng_paths:
                if p.exists():
                    self.db_path = p
                    self.cache_dir = p.parent
                    found = True
                    break
            if not found:
                # 英文路径不存在，尝试从原始数据库复制
                if orig_db.exists():
                    import shutil
                    target = eng_paths[0]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(orig_db), str(target))
                    self.db_path = target
                    self.cache_dir = target.parent
                    found = True
                else:
                    self.cache_dir = root / "data" / "cache"
                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    self.db_path = self.cache_dir / "sector_cache.db"
        else:
            self.db_path = Path(db_path)
            self.cache_dir = self.db_path.parent

        self.metadata_path = self.cache_dir / "cache_metadata.json"
        # 线程本地存储，每个线程保持独立的数据库连接
        self._local = threading.local()
        # 如果数据库已存在，跳过初始化以避免文件锁定问题
        if self.db_path.exists() and self.db_path.stat().st_size > 0:
            logger.info(f"数据库已存在，跳过初始化: {self.db_path}")
        else:
            self._init_database()
        self._load_metadata()

        # 如果元数据明显过期（超过7天未更新），自动从数据库同步
        try:
            last_update_str = self.metadata.get('sw_daily', {}).get('last_update')
            if last_update_str:
                last_update = datetime.fromisoformat(last_update_str)
                if (datetime.now() - last_update).days > 7:
                    self.sync_metadata_from_db()
            else:
                self.sync_metadata_from_db()
        except Exception:
            pass

        # 创建只读临时副本用于Streamlit进程读取（避免文件锁定问题）
        # 临时禁用，直接使用原始路径测试
        self._readonly_db_path = self.db_path
        # self._readonly_db_path = self._create_readonly_copy()

    def _create_readonly_copy(self):
        """创建数据库的临时只读副本，用于绕过Streamlit进程的文件锁定问题"""
        import tempfile
        import shutil
        try:
            tmp_dir = Path(tempfile.gettempdir()) / "trae_sector_cache"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = tmp_dir / "sector_cache_readonly.db"
            # 只在副本不存在或源文件更新时复制
            if not tmp_path.exists() or self.db_path.stat().st_mtime > tmp_path.stat().st_mtime + 10:
                shutil.copy2(str(self.db_path), str(tmp_path))
                logger.info(f"创建只读副本: {tmp_path} ({tmp_path.stat().st_size} bytes)")
            else:
                logger.info(f"使用现有只读副本: {tmp_path}")
            return tmp_path
        except Exception as e:
            logger.warning(f"创建只读副本失败，回退到原始路径: {e}")
            return self.db_path

    @contextmanager
    def _get_connection(self, readonly: bool = False):
        """获取数据库连接的上下文管理器（每次新建连接，避免多进程锁问题）
        
        Args:
            readonly: 为 True 时跳过 finally 中的 commit（纯读操作不应触发写入）
        
        注意：yield 只在 try/finally 中，不在 try/except 中。
        这样 with 块内部的异常（如 pd.read_sql_query 失败）会直接传播给调用者，
        不会被生成器的 except 吞掉重试。
        """
        conn = None
        last_error = None

        # 阶段1：建立连接（带重试）
        for attempt in range(3):
            try:
                conn = sqlite3.connect(str(self.db_path), timeout=30.0)
                conn.execute('PRAGMA busy_timeout=60000')
                # 验证连接可用
                conn.execute("SELECT 1")
                break
            except Exception as e:
                last_error = e
                if conn:
                    try:
                        conn.close()
                    except Exception:
                        pass
                conn = None
                if attempt < 2:
                    import time
                    time.sleep(1.0 * (attempt + 1))

        # 阶段2：如果连接失败，使用内存fallback（仅限读操作）
        if conn is None:
            logger.error(f"数据库连接失败(重试3次): {last_error}")
            logger.error("⚠ 内存数据库 fallback 启用 — 数据不持久化，仅本次调用有效")
            fallback = sqlite3.connect(":memory:")
            fallback._is_fallback = True
            try:
                yield fallback
            finally:
                fallback.close()
        else:
            # 阶段3：正常连接，yield 给调用者使用
            try:
                yield conn
            finally:
                if not readonly:
                    conn.commit()
                conn.close()

    def _close_connection(self):
        """关闭当前线程的数据库连接"""
        if hasattr(self._local, 'conn') and self._local.conn is not None:
            try:
                self._local.conn.close()
            except Exception:
                pass
            self._local.conn = None

    def _init_database(self):
        """初始化数据库表结构"""
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        except Exception as e:
            logger.warning(f"数据库连接失败（可能文件被锁定）: {e}")
            return

        # 尝试启用 WAL 模式支持并发读取
        try:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('PRAGMA busy_timeout=30000')
        except Exception:
            pass
        cursor = conn.cursor()

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sw_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_code TEXT NOT NULL,
                name TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                open REAL, high REAL, low REAL, close REAL,
                vol REAL, amount REAL, pct_chg REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ts_code, trade_date)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS ths_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_code TEXT NOT NULL,
                sector_name TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                open REAL, high REAL, low REAL, close REAL,
                vol REAL, amount REAL, pct_chg REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ts_code, trade_date)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS index_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_code TEXT NOT NULL,
                name TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                open REAL, high REAL, low REAL, close REAL,
                vol REAL, amount REAL, pct_chg REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ts_code, trade_date)
            )
        """)

        # 资金流向表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS moneyflow_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_code TEXT NOT NULL,
                sector_name TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                net_inflow REAL,
                large_net REAL,
                medium_net REAL,
                small_net REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ts_code, trade_date)
            )
        """)

        # 成分股表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sector_stocks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sector_code TEXT NOT NULL,
                sector_name TEXT NOT NULL,
                ts_code TEXT NOT NULL,
                stock_name TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(sector_code, ts_code)
            )
        """)

        # 个股日线表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS stock_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_code TEXT NOT NULL,
                stock_name TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                open REAL, high REAL, low REAL, close REAL,
                vol REAL, amount REAL, pct_chg REAL,
                turnover REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ts_code, trade_date)
            )
        """)

        # 板块资金流向聚合表（用于capital_flow_engine缓存）
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sector_flow_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_code TEXT NOT NULL,
                sector_name TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                sector_type TEXT NOT NULL,
                stock_count INTEGER,
                main_net REAL,
                super_net REAL,
                large_net REAL,
                medium_net REAL,
                small_net REAL,
                pct_chg REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ts_code, trade_date, sector_type)
            )
        """)

        # 索引
        for table, prefix in [('sw_daily', 'sw'), ('ths_daily', 'ths'), ('index_daily', 'idx')]:
            cursor.execute(f"CREATE INDEX IF NOT EXISTS idx_{prefix}_date ON {table}(trade_date)")
            cursor.execute(f"CREATE INDEX IF NOT EXISTS idx_{prefix}_code ON {table}(ts_code)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_mf_date ON moneyflow_daily(trade_date)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_mf_code ON moneyflow_daily(ts_code)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_ss_sector ON sector_stocks(sector_code)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_sd_date ON stock_daily(trade_date)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_sd_code ON stock_daily(ts_code)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_sfd_date ON sector_flow_daily(trade_date)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_sfd_code ON sector_flow_daily(ts_code)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_sfd_type ON sector_flow_daily(sector_type)")

        # FFC资金流量系数表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS ffc_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_code TEXT NOT NULL,
                sector_name TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                sector_type TEXT NOT NULL,
                fi REAL,
                fs REAL,
                ff REAL,
                fd REAL,
                ffc_composite REAL,
                ffc_rank REAL,
                net_inflow REAL,
                main_net REAL,
                total_amount REAL,
                pct_chg REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ts_code, trade_date, sector_type)
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_ffc_date ON ffc_daily(trade_date)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_ffc_code ON ffc_daily(ts_code)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_ffc_type ON ffc_daily(sector_type)")

        conn.commit()
        conn.close()
        logger.info(f"数据库初始化完成: {self.db_path}")

    def _load_metadata(self):
        if self.metadata_path.exists():
            with open(self.metadata_path, 'r', encoding='utf-8') as f:
                self.metadata = json.load(f)
        else:
            self.metadata = {
                'sw_daily': {'latest_date': None, 'record_count': 0, 'last_update': None},
                'ths_daily': {'latest_date': None, 'record_count': 0, 'last_update': None},
                'index_daily': {'latest_date': None, 'record_count': 0, 'last_update': None},
                'moneyflow_daily': {'latest_date': None, 'record_count': 0, 'last_update': None},
                'sector_stocks': {'latest_date': None, 'record_count': 0, 'last_update': None},
                'stock_daily': {'latest_date': None, 'record_count': 0, 'last_update': None},
                'sector_flow_daily': {'latest_date': None, 'record_count': 0, 'last_update': None},
                'ffc_daily': {'latest_date': None, 'record_count': 0, 'last_update': None}
            }

    def _save_metadata(self):
        with open(self.metadata_path, 'w', encoding='utf-8') as f:
            json.dump(self.metadata, f, indent=2, ensure_ascii=False)

    def sync_metadata_from_db(self):
        """从实际数据库同步元数据（修复不一致）"""
        try:
            conn = None
            try:
                conn = sqlite3.connect(str(self.db_path), timeout=30.0)
                conn.execute('PRAGMA busy_timeout=60000')
                tables = ['sw_daily', 'ths_daily', 'index_daily', 'moneyflow_daily',
                          'sector_stocks', 'stock_daily', 'sector_flow_daily', 'ffc_daily']
                for table in tables:
                    try:
                        cursor = conn.execute(f"SELECT MAX(trade_date), COUNT(*) FROM {table}")
                        row = cursor.fetchone()
                        if row and row[0] is not None:
                            self.metadata.setdefault(table, {})
                            self.metadata[table]['latest_date'] = str(row[0])
                            self.metadata[table]['record_count'] = row[1]
                            self.metadata[table]['last_update'] = datetime.now().isoformat()
                    except Exception as e:
                        logger.warning(f"同步元数据失败 ({table}): {e}")
                self._save_metadata()
                logger.info("元数据同步完成")
            finally:
                if conn:
                    try:
                        conn.close()
                    except Exception:
                        pass
        except Exception as e:
            logger.error(f"同步元数据异常: {e}")

    def get_latest_date(self, table: str, ts_code: str = None) -> Optional[str]:
        """获取指定表的最新数据日期（使用临时只读副本避免锁冲突）"""
        conn = None
        try:
            db_path = self._readonly_db_path
            conn = sqlite3.connect(str(db_path), timeout=30.0)
            conn.execute('PRAGMA busy_timeout=60000')
            cursor = conn.cursor()
            if ts_code:
                cursor.execute(f"SELECT MAX(trade_date) FROM {table} WHERE ts_code = ?", (ts_code,))
            else:
                cursor.execute(f"SELECT MAX(trade_date) FROM {table}")
            result = cursor.fetchone()[0]
            return result
        except Exception as e:
            logger.error(f"获取最新日期失败: {e}")
            return None
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    def _read_data_inner(self, table: str, start_date: str = None, end_date: str = None,
                         ts_code: str = None) -> pd.DataFrame:
        """read_data的核心执行逻辑（单次尝试，使用临时只读副本避免锁冲突）"""
        conn = None
        try:
            # 使用临时只读副本路径，避免Streamlit进程的文件锁定问题
            db_path = self._readonly_db_path
            conn = sqlite3.connect(str(db_path), timeout=30.0)
            conn.execute('PRAGMA busy_timeout=60000')
            conn.execute('PRAGMA busy_timeout=60000')

            query = f"SELECT * FROM {table} WHERE 1=1"
            params = []
            if start_date:
                query += " AND trade_date >= ?"
                params.append(start_date)
            if end_date:
                query += " AND trade_date <= ?"
                params.append(end_date)
            if ts_code:
                query += " AND ts_code = ?"
                params.append(ts_code)
            query += " ORDER BY ts_code, trade_date"

            cursor = conn.execute(query, params)
            rows = cursor.fetchall()
            if not rows:
                return pd.DataFrame()
            columns = [desc[0] for desc in cursor.description]
            return pd.DataFrame(rows, columns=columns)
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    def read_data(self, table: str, start_date: str = None, end_date: str = None,
                  ts_code: str = None) -> pd.DataFrame:
        """从缓存读取数据（带重试，解决间歇性文件锁定问题）"""
        import time
        last_error = None
        for attempt in range(5):
            try:
                result = self._read_data_inner(table, start_date, end_date, ts_code)
                if attempt > 0:
                    logger.info(f"read_data 第{attempt+1}次尝试成功, table={table}, rows={len(result)}")
                return result
            except Exception as e:
                last_error = e
                if attempt < 4:
                    wait = 0.5 * (2 ** attempt)  # 0.5s, 1s, 2s, 4s
                    logger.warning(f"read_data 第{attempt+1}次失败 (table={table}): {e}, {wait}s后重试...")
                    time.sleep(wait)
        logger.error(f"read_data 重试5次全部失败 (table={table}): {last_error}")
        return pd.DataFrame()

    def write_data(self, table: str, df: pd.DataFrame) -> int:
        """写入数据到缓存（UPSERT）"""
        if df is None or df.empty:
            return 0

        with self._get_connection() as conn:
            try:
                if table == 'sw_daily':
                    columns = ['ts_code', 'name', 'trade_date', 'open', 'high', 'low',
                              'close', 'vol', 'amount', 'pct_chg']
                elif table == 'ths_daily':
                    columns = ['ts_code', 'sector_name', 'trade_date', 'open', 'high',
                              'low', 'close', 'vol', 'amount', 'pct_chg']
                elif table == 'index_daily':
                    columns = ['ts_code', 'name', 'trade_date', 'open', 'high', 'low',
                              'close', 'vol', 'amount', 'pct_chg']
                else:
                    raise ValueError(f"未知表名: {table}")

                # 确保列存在
                for col in columns:
                    if col not in df.columns:
                        df[col] = None

                cursor = conn.cursor()
                placeholders = ','.join(['?' for _ in columns])
                col_str = ','.join(columns)

                # 使用to_records替代iterrows，性能提升10-100倍
                rows = df[columns].to_records(index=False).tolist()

                cursor.executemany(
                    f"INSERT OR REPLACE INTO {table} ({col_str}) VALUES ({placeholders})",
                    rows
                )
                conn.commit()

                # 更新元数据
                latest_date = df['trade_date'].max()
                if latest_date:
                    self.metadata[table]['latest_date'] = str(latest_date)
                    self.metadata[table]['last_update'] = datetime.now().isoformat()
                    cursor.execute(f"SELECT COUNT(*) FROM {table}")
                    self.metadata[table]['record_count'] = cursor.fetchone()[0]
                    self._save_metadata()

                logger.info(f"写入 {table} 成功，共 {len(rows)} 条记录，最新日期: {latest_date}")
                return len(rows)

            except Exception as e:
                logger.error(f"写入缓存失败: {e}")
                conn.rollback()
                return 0

    def clear_cache(self, table: str = None):
        """清空缓存"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                if table:
                    cursor.execute(f"DELETE FROM {table}")
                else:
                    for t in ['sw_daily', 'ths_daily', 'index_daily']:
                        cursor.execute(f"DELETE FROM {t}")
                conn.commit()

                if table:
                    self.metadata[table] = {'latest_date': None, 'record_count': 0, 'last_update': None}
                else:
                    for t in ['sw_daily', 'ths_daily', 'index_daily']:
                        self.metadata[t] = {'latest_date': None, 'record_count': 0, 'last_update': None}
                self._save_metadata()
                logger.info(f"缓存已清空: {table or '全部'}")
            except Exception as e:
                logger.error(f"清空缓存失败: {e}")

    def get_cache_stats(self) -> dict:
        """获取缓存统计信息"""
        stats = {}
        for table in ['sw_daily', 'ths_daily', 'index_daily']:
            stats[table] = {
                'latest_date': self.metadata[table].get('latest_date'),
                'record_count': self.metadata[table].get('record_count', 0),
                'last_update': self.metadata[table].get('last_update'),
            }
        return stats

    # ==================== 资金流向相关方法 ====================

    def write_moneyflow(self, df: pd.DataFrame) -> int:
        """写入资金流向数据"""
        if df is None or df.empty:
            return 0
        with self._get_connection() as conn:
            try:
                columns = ['ts_code', 'sector_name', 'trade_date', 'net_inflow', 'large_net', 'medium_net', 'small_net']
                for col in columns:
                    if col not in df.columns:
                        df[col] = None
                cursor = conn.cursor()
                placeholders = ','.join(['?' for _ in columns])
                col_str = ','.join(columns)
                rows = df[columns].to_records(index=False).tolist()
                cursor.executemany(
                    f"INSERT OR REPLACE INTO moneyflow_daily ({col_str}) VALUES ({placeholders})",
                    rows
                )
                conn.commit()
                latest = df['trade_date'].max()
                if latest:
                    self.metadata['moneyflow_daily']['latest_date'] = str(latest)
                    self.metadata['moneyflow_daily']['last_update'] = datetime.now().isoformat()
                    cursor.execute("SELECT COUNT(*) FROM moneyflow_daily")
                    self.metadata['moneyflow_daily']['record_count'] = cursor.fetchone()[0]
                    self._save_metadata()
                logger.info(f"写入 moneyflow_daily 成功，共 {len(rows)} 条")
                return len(rows)
            except Exception as e:
                logger.error(f"写入资金流向失败: {e}")
                conn.rollback()
                return 0

    # ==================== 成分股相关方法 ====================

    def read_sector_stocks(self, sector_code: str) -> pd.DataFrame:
        """读取板块成分股"""
        with self._get_connection(readonly=True) as conn:
            try:
                cursor = conn.execute(
                    "SELECT * FROM sector_stocks WHERE sector_code = ?",
                    (sector_code,)
                )
                rows = cursor.fetchall()
                if not rows:
                    return pd.DataFrame()
                columns = [desc[0] for desc in cursor.description]
                return pd.DataFrame(rows, columns=columns)
            except:
                return pd.DataFrame()

    def write_sector_stocks(self, df: pd.DataFrame) -> int:
        """写入板块成分股"""
        if df is None or df.empty:
            return 0
        with self._get_connection() as conn:
            try:
                # API返回的列名映射: ts_code -> sector_code, con_code -> ts_code, con_name -> stock_name
                df_write = df.copy()
                # 检查是否是原始API格式（有con_code列）
                if 'con_code' in df_write.columns:
                    # 保留已有sector_code/sector_name（由调用方设置），只映射个股列
                    if 'sector_code' not in df_write.columns:
                        df_write = df_write.rename(columns={'ts_code': 'sector_code'})
                    else:
                        # sector_code已存在，删除原始ts_code列避免重复
                        if 'ts_code' in df_write.columns:
                            df_write = df_write.drop(columns=['ts_code'])
                    df_write = df_write.rename(columns={
                        'con_code': 'ts_code',
                        'con_name': 'stock_name'
                    })
                for col in ['sector_code', 'sector_name', 'ts_code', 'stock_name']:
                    if col not in df_write.columns:
                        df_write[col] = None
                # 为NULL字段设默认值
                df_write['sector_name'] = df_write['sector_name'].fillna('')
                df_write['stock_name'] = df_write['stock_name'].fillna('')
                df_write['sector_code'] = df_write['sector_code'].fillna('')
                df_write['ts_code'] = df_write['ts_code'].fillna('')
                columns = ['sector_code', 'sector_name', 'ts_code', 'stock_name']
                cursor = conn.cursor()
                placeholders = ','.join(['?' for _ in columns])
                col_str = ','.join(columns)
                rows = df_write[columns].fillna('').to_records(index=False).tolist()
                cursor.executemany(
                    f"INSERT OR REPLACE INTO sector_stocks ({col_str}) VALUES ({placeholders})",
                    rows
                )
                conn.commit()
                logger.info(f"写入 sector_stocks 成功，共 {len(rows)} 条")
                return len(rows)
            except Exception as e:
                logger.error(f"写入成分股失败: {e}")
                conn.rollback()
                return 0

    # ==================== 个股日线相关方法 ====================

    def read_stock_daily(self, ts_code: str, limit: int = None) -> pd.DataFrame:
        """读取个股日线数据"""
        with self._get_connection(readonly=True) as conn:
            try:
                query = "SELECT * FROM stock_daily WHERE ts_code = ? ORDER BY trade_date DESC"
                if limit:
                    query += f" LIMIT {limit}"
                cursor = conn.execute(query, (ts_code,))
                rows = cursor.fetchall()
                if not rows:
                    return pd.DataFrame()
                columns = [desc[0] for desc in cursor.description]
                return pd.DataFrame(rows, columns=columns)
            except:
                return pd.DataFrame()

    def write_stock_daily(self, df: pd.DataFrame, ts_code: str) -> int:
        """写入个股日线数据"""
        if df is None or df.empty:
            return 0
        with self._get_connection() as conn:
            try:
                df_write = df.copy()
                # 确保 ts_code 存在
                if 'ts_code' not in df_write.columns:
                    df_write['ts_code'] = ts_code
                # stock_name 可能不存在于API返回中，用ts_code代替
                if 'stock_name' not in df_write.columns:
                    df_write['stock_name'] = ts_code
                columns = ['ts_code', 'stock_name', 'trade_date', 'open', 'high', 'low', 'close', 'vol', 'amount', 'pct_chg', 'turnover']
                numeric_cols = {'open', 'high', 'low', 'close', 'vol', 'amount', 'pct_chg', 'turnover'}
                for col in columns:
                    if col not in df_write.columns:
                        df_write[col] = None
                    elif col in numeric_cols:
                        df_write[col] = pd.to_numeric(df_write[col], errors='coerce')
                cursor = conn.cursor()
                placeholders = ','.join(['?' for _ in columns])
                col_str = ','.join(columns)
                rows = df_write[columns].to_records(index=False).tolist()
                cursor.executemany(
                    f"INSERT OR REPLACE INTO stock_daily ({col_str}) VALUES ({placeholders})",
                    rows
                )
                conn.commit()
                logger.info(f"写入 stock_daily 成功，共 {len(rows)} 条")
                return len(rows)
            except Exception as e:
                logger.error(f"写入个股日线失败: {e}")
                conn.rollback()
                return 0

    def write_turnover(self, df: pd.DataFrame) -> int:
        """批量写入换手率到 stock_daily 表（UPSERT 方式）

        使用 INSERT OR REPLACE 替代逐行 UPDATE/INSERT，性能提升 100x+。

        Args:
            df: 需包含 ts_code, trade_date, turnover_rate 列

        Returns:
            写入的记录数
        """
        if df is None or df.empty:
            return 0
        with self._get_connection() as conn:
            try:
                cursor = conn.cursor()
                # 准备批量行：读取已有记录的完整字段，仅覆盖 turnover
                cols = ['ts_code', 'stock_name', 'trade_date', 'open', 'high', 'low',
                        'close', 'vol', 'amount', 'pct_chg', 'turnover']
                placeholders = ','.join(['?' for _ in cols])
                col_str = ','.join(cols)

                # 批量查询已有记录
                ts_codes = df['ts_code'].unique().tolist()
                trade_dates = df['trade_date'].unique().tolist()
                if not ts_codes or not trade_dates:
                    return 0

                # 分批查询避免 SQL 过长
                existing = {}
                batch_size = 500
                for i in range(0, len(ts_codes), batch_size):
                    batch_codes = ts_codes[i:i + batch_size]
                    ph = ','.join(['?' for _ in batch_codes])
                    ph2 = ','.join(['?' for _ in trade_dates])
                    query = f"SELECT * FROM stock_daily WHERE ts_code IN ({ph}) AND trade_date IN ({ph2})"
                    params = batch_codes + trade_dates
                    rows = cursor.execute(query, params).fetchall()
                    if rows:
                        col_names = [desc[0] for desc in cursor.description]
                        for row in rows:
                            key = (row[col_names.index('ts_code')], row[col_names.index('trade_date')])
                            existing[key] = row

                # 构建完整行（已有记录更新 turnover，新记录其余列为 None）
                rows = []
                for rec in df[['ts_code', 'trade_date', 'turnover_rate']].to_records(index=False):
                    ts_code, trade_date, turnover_rate = str(rec[0]), str(rec[1]), rec[2]
                    if not ts_code or not trade_date:
                        continue
                    turnover = float(turnover_rate) if pd.notna(turnover_rate) else None
                    key = (ts_code, trade_date)
                    if key in existing:
                        # 已有记录：保留原值，仅更新 turnover
                        old = existing[key]
                        col_names = [desc[0] for desc in cursor.description]
                        old_dict = dict(zip(col_names, old))
                        row_tuple = tuple(old_dict.get(c) for c in cols)
                        # 替换 turnover 列（索引10）
                        row_list = list(row_tuple)
                        row_list[cols.index('turnover')] = turnover
                        rows.append(tuple(row_list))
                    else:
                        # 新记录
                        row = [None] * len(cols)
                        row[cols.index('ts_code')] = ts_code
                        row[cols.index('stock_name')] = ts_code
                        row[cols.index('trade_date')] = trade_date
                        row[cols.index('turnover')] = turnover
                        rows.append(tuple(row))

                if rows:
                    cursor.executemany(
                        f"INSERT OR REPLACE INTO stock_daily ({col_str}) VALUES ({placeholders})",
                        rows
                    )
                conn.commit()
                logger.info(f"写入换手率成功，共 {len(rows)} 条")
                return len(rows)
            except Exception as e:
                logger.error(f"写入换手率失败: {e}")
                conn.rollback()
                return 0

    # ==================== 板块资金流向聚合缓存 ====================

    def read_sector_flow(self, trade_date: str, sector_type: str = 'industry') -> pd.DataFrame:
        """读取板块资金流向聚合数据"""
        with self._get_connection(readonly=True) as conn:
            if getattr(conn, '_is_fallback', False):
                return pd.DataFrame()
            try:
                cursor = conn.execute(
                    "SELECT * FROM sector_flow_daily WHERE trade_date = ? AND sector_type = ?",
                    (trade_date, sector_type)
                )
                rows = cursor.fetchall()
                if not rows:
                    return pd.DataFrame()
                columns = [desc[0] for desc in cursor.description]
                return pd.DataFrame(rows, columns=columns)
            except Exception as e:
                logger.error(f"读取板块资金流向缓存失败: {e}")
                return pd.DataFrame()

    def write_sector_flow(self, df: pd.DataFrame, trade_date: str, sector_type: str = 'industry') -> int:
        """写入板块资金流向聚合数据"""
        if df is None or df.empty:
            return 0
        with self._get_connection() as conn:
            try:
                # 确保必要列存在
                columns = ['ts_code', 'sector_name', 'stock_count', 'main_net', 'super_net',
                           'large_net', 'medium_net', 'small_net', 'pct_chg']
                for col in columns:
                    if col not in df.columns:
                        df[col] = None

                # 添加trade_date和sector_type
                df = df.copy()
                df['trade_date'] = trade_date
                df['sector_type'] = sector_type

                cursor = conn.cursor()
                # 先删除旧数据
                cursor.execute(
                    "DELETE FROM sector_flow_daily WHERE trade_date = ? AND sector_type = ?",
                    (trade_date, sector_type)
                )

                insert_cols = ['ts_code', 'sector_name', 'trade_date', 'sector_type',
                               'stock_count', 'main_net', 'super_net', 'large_net',
                               'medium_net', 'small_net', 'pct_chg']
                placeholders = ','.join(['?' for _ in insert_cols])
                col_str = ','.join(insert_cols)

                rows = df[insert_cols].to_records(index=False).tolist()
                cursor.executemany(
                    f"INSERT INTO sector_flow_daily ({col_str}) VALUES ({placeholders})",
                    rows
                )
                conn.commit()

                # 更新元数据
                self.metadata['sector_flow_daily']['latest_date'] = trade_date
                self.metadata['sector_flow_daily']['last_update'] = datetime.now().isoformat()
                cursor.execute("SELECT COUNT(*) FROM sector_flow_daily")
                self.metadata['sector_flow_daily']['record_count'] = cursor.fetchone()[0]
                self._save_metadata()

                logger.info(f"写入 sector_flow_daily 成功，共 {len(rows)} 条，日期: {trade_date}, 类型: {sector_type}")
                return len(rows)
            except Exception as e:
                logger.error(f"写入板块资金流向缓存失败: {e}")
                conn.rollback()
                return 0

    def get_latest_sector_flow_date(self, sector_type: str = 'industry') -> Optional[str]:
        """获取板块资金流向最新缓存日期"""
        with self._get_connection(readonly=True) as conn:
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT MAX(trade_date) FROM sector_flow_daily WHERE sector_type = ?",
                    (sector_type,)
                )
                result = cursor.fetchone()[0]
                return result
            except Exception as e:
                logger.error(f"获取最新板块资金流向日期失败: {e}")
                return None

    # ==================== FFC资金流量系数缓存 ====================

    def read_ffc_daily(self, trade_date: str = None, sector_type: str = None,
                       start_date: str = None, end_date: str = None) -> pd.DataFrame:
        """读取FFC日度数据，支持按日期、类型、日期范围过滤"""
        with self._get_connection(readonly=True) as conn:
            try:
                query = "SELECT * FROM ffc_daily WHERE 1=1"
                params = []
                if trade_date:
                    query += " AND trade_date = ?"
                    params.append(trade_date)
                if sector_type:
                    query += " AND sector_type = ?"
                    params.append(sector_type)
                if start_date:
                    query += " AND trade_date >= ?"
                    params.append(start_date)
                if end_date:
                    query += " AND trade_date <= ?"
                    params.append(end_date)
                query += " ORDER BY trade_date DESC, ffc_composite DESC"
                cursor = conn.execute(query, params)
                rows = cursor.fetchall()
                if not rows:
                    return pd.DataFrame()
                columns = [desc[0] for desc in cursor.description]
                return pd.DataFrame(rows, columns=columns)
            except Exception as e:
                logger.error(f"读取FFC数据失败: {e}")
                return pd.DataFrame()

    def write_ffc_daily(self, df: pd.DataFrame) -> int:
        """写入FFC日度数据（UPSERT）"""
        if df is None or df.empty:
            return 0
        with self._get_connection() as conn:
            try:
                columns = ['ts_code', 'sector_name', 'trade_date', 'sector_type',
                           'fi', 'fs', 'ff', 'fd', 'ffc_composite', 'ffc_rank',
                           'net_inflow', 'main_net', 'total_amount', 'pct_chg']
                df = df.copy()
                for col in columns:
                    if col not in df.columns:
                        df[col] = None

                # 确保trade_date不为空，且为字符串格式
                if 'trade_date' in df.columns:
                    df['trade_date'] = df['trade_date'].astype(str)
                    # 过滤掉空值行
                    df = df[df['trade_date'].notna() & (df['trade_date'] != 'None') & (df['trade_date'] != 'nan')]

                if df.empty:
                    logger.warning("FFC数据过滤后为空，跳过写入")
                    return 0

                cursor = conn.cursor()
                placeholders = ','.join(['?' for _ in columns])
                col_str = ','.join(columns)

                rows = df[columns].to_records(index=False).tolist()
                cursor.executemany(
                    f"INSERT OR REPLACE INTO ffc_daily ({col_str}) VALUES ({placeholders})",
                    rows
                )
                conn.commit()

                # 更新元数据（兼容旧metadata文件无ffc_daily键的情况）
                if 'ffc_daily' not in self.metadata:
                    self.metadata['ffc_daily'] = {'latest_date': None, 'record_count': 0, 'last_update': None}
                latest_date = df['trade_date'].max() if 'trade_date' in df.columns else None
                if latest_date:
                    self.metadata['ffc_daily']['latest_date'] = str(latest_date)
                self.metadata['ffc_daily']['last_update'] = datetime.now().isoformat()
                cursor.execute("SELECT COUNT(*) FROM ffc_daily")
                self.metadata['ffc_daily']['record_count'] = cursor.fetchone()[0]
                self._save_metadata()

                logger.info(f"写入 ffc_daily 成功，共 {len(rows)} 条")
                return len(rows)
            except Exception as e:
                logger.error(f"写入FFC数据失败: {e}")
                conn.rollback()
                return 0

    def get_latest_ffc_date(self, sector_type: str = 'industry') -> Optional[str]:
        """获取FFC数据最新日期"""
        with self._get_connection(readonly=True) as conn:
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT MAX(trade_date) FROM ffc_daily WHERE sector_type = ?",
                    (sector_type,)
                )
                result = cursor.fetchone()[0]
                return result
            except Exception as e:
                logger.error(f"获取最新FFC日期失败: {e}")
                return None
