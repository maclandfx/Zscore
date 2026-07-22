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

# Python 3.14+ sqlite3.Connection 不支持弱引用，用线程安全的 set 标记 fallback 连接
_FALLBACK_CONNS: set = set()
_FALLBACK_LOCK = threading.Lock()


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
        # 即使数据库已存在，也调用初始化以确保新表/索引被创建（IF NOT EXISTS 安全）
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
                conn.execute('PRAGMA journal_mode=WAL')
                conn.execute('PRAGMA busy_timeout=60000')
                conn.execute('PRAGMA wal_autocheckpoint=1000')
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
            with _FALLBACK_LOCK:
                _FALLBACK_CONNS.add(id(fallback))
            try:
                yield fallback
            finally:
                with _FALLBACK_LOCK:
                    _FALLBACK_CONNS.discard(id(fallback))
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
        """初始化数据库表结构（多进程安全：失败时静默返回，表已由其他进程创建）"""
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

        try:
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

            # 板块级融资融券聚合表
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS margin_daily (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_code TEXT NOT NULL,
                    sector_name TEXT NOT NULL,
                    trade_date TEXT NOT NULL,
                    rzye REAL,
                    rzmre REAL,
                    rzche REAL,
                    rzjme REAL,
                    rqye REAL,
                    stock_count INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(ts_code, trade_date)
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_md_date ON margin_daily(trade_date)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_md_code ON margin_daily(ts_code)")

            # 短线信号推送缓存
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS short_signal_cache (
                    trade_date TEXT PRIMARY KEY,
                    summary_json TEXT NOT NULL,
                    pushed_at TEXT
                )
            ''')

            # 交易记录表（portfolio）
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS portfolio (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trade_date TEXT NOT NULL,
                    ts_code TEXT NOT NULL,
                    name TEXT NOT NULL,
                    type TEXT NOT NULL,
                    action TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    price REAL NOT NULL,
                    amount REAL NOT NULL,
                    signal_type TEXT,
                    z_score REAL,
                    position_after INTEGER,
                    cash_after REAL,
                    total_asset_after REAL,
                    reason TEXT,
                    created_at TEXT DEFAULT (datetime('now', 'localtime'))
                )
            ''')

            # 当前持仓快照表（portfolio_status）
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS portfolio_status (
                    ts_code TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    type TEXT NOT NULL,
                    entry_date TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    entry_signal TEXT NOT NULL,
                    entry_z_score REAL NOT NULL,
                    quantity INTEGER NOT NULL,
                    current_signal TEXT,
                    current_z_score REAL,
                    suggested_action TEXT,
                    last_update TEXT,
                    stop_loss_price REAL,
                    liquidation_phase TEXT
                )
            ''')

            # 信号准确率跟踪表（signal_performance）
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS signal_performance (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal_date TEXT NOT NULL,
                    ts_code TEXT NOT NULL,
                    name TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    z_score REAL NOT NULL,
                    predicted_direction TEXT,
                    entry_price REAL,
                    return_5d REAL,
                    return_10d REAL,
                    direction_5d TEXT,
                    direction_10d TEXT,
                    is_correct_5d INTEGER,
                    is_correct_10d INTEGER,
                    evaluated_at TEXT
                )
            ''')

            # 新表索引
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_portfolio_date ON portfolio(trade_date)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_portfolio_code ON portfolio(ts_code)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_signal_perf_date ON signal_performance(signal_date)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_signal_perf_code ON signal_performance(ts_code)")

            conn.commit()
            conn.close()
            logger.info(f"数据库初始化完成: {self.db_path}")
        except sqlite3.OperationalError as e:
            # 多进程/多线程并发时，其他进程可能已持有数据库锁
            logger.warning(f"数据库初始化被跳过（其他进程已初始化）: {e}")
            try:
                conn.close()
            except Exception:
                pass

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
                'ffc_daily': {'latest_date': None, 'record_count': 0, 'last_update': None},
                'portfolio': {'latest_date': None, 'record_count': 0, 'last_update': None},
                'portfolio_status': {'latest_date': None, 'record_count': 0, 'last_update': None},
                'signal_performance': {'latest_date': None, 'record_count': 0, 'last_update': None}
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
          'sector_stocks', 'stock_daily', 'sector_flow_daily', 'ffc_daily',
          'margin_daily',
          'portfolio', 'portfolio_status', 'signal_performance']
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
            db_path = self.db_path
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
            # 使用主数据库路径（WAL模式支持并发读）
            db_path = self.db_path
            conn = sqlite3.connect(str(db_path), timeout=30.0)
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
                elif table == 'margin_daily':
                    columns = ['ts_code', 'sector_name', 'trade_date',
                              'rzye', 'rzmre', 'rzche', 'rzjme', 'rqye', 'stock_count']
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
                    self.metadata.setdefault(table, {})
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
            except Exception:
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
            except Exception:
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

        使用临时表精确匹配 (ts_code, trade_date) 对，避免笛卡尔积。

        Args:
            df: 需含 ts_code, trade_date, turnover_rate 列

        Returns:
            写入的记录数
        """
        if df is None or df.empty:
            return 0
        with self._get_connection() as conn:
            try:
                cursor = conn.cursor()
                cols = ['ts_code', 'stock_name', 'trade_date', 'open', 'high', 'low',
                        'close', 'vol', 'amount', 'pct_chg', 'turnover']
                placeholders = ','.join(['?' for _ in cols])
                col_str = ','.join(cols)
                turnover_idx = cols.index('turnover')

                # 用临时表精确匹配 (ts_code, trade_date)，避免笛卡尔积
                cursor.execute("CREATE TEMP TABLE _turnover_match (ts_code TEXT, trade_date TEXT)")
                match_rows = [(str(r[0]), str(r[1])) for r in df[['ts_code', 'trade_date']].to_records(index=False)]
                if not match_rows:
                    return 0
                cursor.executemany("INSERT INTO _turnover_match VALUES (?, ?)", match_rows)

                query = ("SELECT stock_daily.* FROM stock_daily "
                         "INNER JOIN _turnover_match m "
                         "ON stock_daily.ts_code = m.ts_code AND stock_daily.trade_date = m.trade_date")
                existing_rows = cursor.execute(query).fetchall()
                col_names = [desc[0] for desc in cursor.description]
                existing = {}
                for row in existing_rows:
                    key = (row[col_names.index('ts_code')], row[col_names.index('trade_date')])
                    existing[key] = dict(zip(col_names, row))

                cursor.execute("DROP TABLE _turnover_match")

                # 构建完整行
                rows = []
                for rec in df[['ts_code', 'trade_date', 'turnover_rate']].to_records(index=False):
                    ts_code, trade_date, turnover_rate = str(rec[0]), str(rec[1]), rec[2]
                    if not ts_code or not trade_date:
                        continue
                    turnover = float(turnover_rate) if pd.notna(turnover_rate) else None
                    key = (ts_code, trade_date)
                    if key in existing:
                        row_list = [existing[key].get(c) for c in cols]
                        row_list[turnover_idx] = turnover
                        rows.append(tuple(row_list))
                    else:
                        row = [None] * len(cols)
                        row[cols.index('ts_code')] = ts_code
                        row[cols.index('stock_name')] = ts_code
                        row[cols.index('trade_date')] = trade_date
                        row[turnover_idx] = turnover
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
            if id(conn) in _FALLBACK_CONNS:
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

    # ==================== 投资组合相关方法 ====================

    def write_portfolio_trade(self, trade_dict: dict) -> int:
        """插入一条交易记录到 portfolio 表"""
        if not trade_dict:
            return 0
        columns = [
            'trade_date', 'ts_code', 'name', 'type', 'action',
            'quantity', 'price', 'amount', 'signal_type', 'z_score',
            'position_after', 'cash_after', 'total_asset_after', 'reason'
        ]
        with self._get_connection() as conn:
            try:
                cursor = conn.cursor()
                placeholders = ','.join(['?' for _ in columns])
                col_str = ','.join(columns)
                values = [trade_dict.get(c) for c in columns]
                cursor.execute(
                    f"INSERT INTO portfolio ({col_str}) VALUES ({placeholders})",
                    values
                )
                conn.commit()
                logger.info(f"写入 portfolio 交易记录: {trade_dict.get('ts_code')} {trade_dict.get('action')}")
                return cursor.rowcount
            except Exception as e:
                logger.error(f"写入 portfolio 交易记录失败: {e}")
                conn.rollback()
                return 0

    def read_portfolio_status(self) -> pd.DataFrame:
        """读取当前持仓快照"""
        with self._get_connection(readonly=True) as conn:
            try:
                cursor = conn.execute("SELECT * FROM portfolio_status")
                rows = cursor.fetchall()
                if not rows:
                    return pd.DataFrame()
                columns = [desc[0] for desc in cursor.description]
                return pd.DataFrame(rows, columns=columns)
            except Exception as e:
                logger.error(f"读取 portfolio_status 失败: {e}")
                return pd.DataFrame()

    def upsert_portfolio_status(self, holding_dict: dict) -> int:
        """插入或替换一条持仓记录（INSERT OR REPLACE）"""
        if not holding_dict:
            return 0
        columns = [
            'ts_code', 'name', 'type', 'entry_date', 'entry_price',
            'entry_signal', 'entry_z_score', 'quantity', 'current_signal',
            'current_z_score', 'suggested_action', 'last_update',
            'stop_loss_price', 'liquidation_phase'
        ]
        with self._get_connection() as conn:
            try:
                cursor = conn.cursor()
                placeholders = ','.join(['?' for _ in columns])
                col_str = ','.join(columns)
                values = [holding_dict.get(c) for c in columns]
                cursor.execute(
                    f"INSERT OR REPLACE INTO portfolio_status ({col_str}) VALUES ({placeholders})",
                    values
                )
                conn.commit()
                logger.info(f"更新 portfolio_status: {holding_dict.get('ts_code')}")
                return cursor.rowcount
            except Exception as e:
                logger.error(f"更新 portfolio_status 失败: {e}")
                conn.rollback()
                return 0

    def delete_portfolio_status(self, ts_code: str) -> int:
        """卖出后删除持仓记录"""
        if not ts_code:
            return 0
        with self._get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM portfolio_status WHERE ts_code = ?",
                    (ts_code,)
                )
                conn.commit()
                logger.info(f"删除 portfolio_status: {ts_code}")
                return cursor.rowcount
            except Exception as e:
                logger.error(f"删除 portfolio_status 失败: {e}")
                conn.rollback()
                return 0

    def read_portfolio_trades(self, start_date: str = None, end_date: str = None) -> pd.DataFrame:
        """读取交易历史，支持可选日期过滤"""
        with self._get_connection(readonly=True) as conn:
            try:
                query = "SELECT * FROM portfolio WHERE 1=1"
                params = []
                if start_date:
                    query += " AND trade_date >= ?"
                    params.append(start_date)
                if end_date:
                    query += " AND trade_date <= ?"
                    params.append(end_date)
                query += " ORDER BY trade_date DESC, id DESC"
                cursor = conn.execute(query, params)
                rows = cursor.fetchall()
                if not rows:
                    return pd.DataFrame()
                columns = [desc[0] for desc in cursor.description]
                return pd.DataFrame(rows, columns=columns)
            except Exception as e:
                logger.error(f"读取 portfolio 交易历史失败: {e}")
                return pd.DataFrame()

    # ==================== 信号准确率跟踪方法 ====================

    def write_signal_performance(self, signal_dict: dict) -> int:
        """记录一条信号用于后续回测验证"""
        if not signal_dict:
            return 0
        columns = [
            'signal_date', 'ts_code', 'name', 'signal_type', 'z_score',
            'predicted_direction', 'entry_price'
        ]
        with self._get_connection() as conn:
            try:
                cursor = conn.cursor()
                placeholders = ','.join(['?' for _ in columns])
                col_str = ','.join(columns)
                values = [signal_dict.get(c) for c in columns]
                cursor.execute(
                    f"INSERT INTO signal_performance ({col_str}) VALUES ({placeholders})",
                    values
                )
                conn.commit()
                logger.info(f"写入 signal_performance: {signal_dict.get('ts_code')} {signal_dict.get('signal_type')}")
                return cursor.rowcount
            except Exception as e:
                logger.error(f"写入 signal_performance 失败: {e}")
                conn.rollback()
                return 0

    def read_signal_performance(self, evaluated_only: bool = False) -> pd.DataFrame:
        """读取信号记录，可选仅返回已评估的记录"""
        with self._get_connection(readonly=True) as conn:
            try:
                query = "SELECT * FROM signal_performance WHERE 1=1"
                params = []
                if evaluated_only:
                    query += " AND evaluated_at IS NOT NULL"
                query += " ORDER BY signal_date DESC, id DESC"
                cursor = conn.execute(query, params)
                rows = cursor.fetchall()
                if not rows:
                    return pd.DataFrame()
                columns = [desc[0] for desc in cursor.description]
                return pd.DataFrame(rows, columns=columns)
            except Exception as e:
                logger.error(f"读取 signal_performance 失败: {e}")
                return pd.DataFrame()

    def update_signal_performance(self, record_id: int, updates: dict) -> int:
        """更新信号回测结果（如收益率、方向判断等）"""
        if not record_id or not updates:
            return 0
        allowed_cols = {
            'return_5d', 'return_10d', 'direction_5d', 'direction_10d',
            'is_correct_5d', 'is_correct_10d', 'evaluated_at'
        }
        valid_updates = {k: v for k, v in updates.items() if k in allowed_cols}
        if not valid_updates:
            return 0
        with self._get_connection() as conn:
            try:
                cursor = conn.cursor()
                set_clause = ','.join([f"{k} = ?" for k in valid_updates.keys()])
                values = list(valid_updates.values()) + [record_id]
                cursor.execute(
                    f"UPDATE signal_performance SET {set_clause} WHERE id = ?",
                    values
                )
                conn.commit()
                logger.info(f"更新 signal_performance id={record_id}")
                return cursor.rowcount
            except Exception as e:
                logger.error(f"更新 signal_performance 失败: {e}")
                conn.rollback()
                return 0
