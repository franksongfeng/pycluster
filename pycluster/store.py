#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.

##############################################################################
# Libraries
##############################################################################

import inspect
import re
import os
import datetime
import subprocess
from typing import Optional
from contextlib import asynccontextmanager

import asyncpg
from tornado.ioloop import IOLoop
from tortoise.exceptions import OperationalError
from tortoise.transactions import in_transaction
from tortoise import Tortoise, fields, models
from urllib.parse import quote_plus, unquote_plus

from pycluster.constants import Config
from pycluster.log import Log


##############################################################################
# Constants and Variables and Functions
##############################################################################

_logger = Log(__name__)


def set_store_logger(logger: Log) -> None:
    global _logger
    _logger = logger


def caller_module(idx=1):
    # stack[0]    caller_module() 自己
    # stack[1]    init_database()（它调用了 caller_module()）
    # stack[2]    调用 init_database() 的那个函数（最终用户代码）
    caller_frame = inspect.stack()[idx]
    return inspect.getmodule(caller_frame[0])


def make_connection_str(setting: dict) -> str:
    if "category" not in setting:
        raise ValueError(f"Miss category parameter in setting {setting}")
    category = setting["category"]

    conn_str = ""
    if category == "sqlite":
        conn_str = '{}://{}'.format(
            category,
            setting["file"]
            )
    elif category == "postgres":
        required = ["usr", "psw", "host", "port", "name"]
        missing = [k for k in required if k not in setting]
        if missing:
            raise ValueError(f"Miss parameter: {missing}")
        else:
            conn_str = '{}://{}:{}@{}:{}/{}'.format(
                category,
                quote_plus(setting["usr"]),
                quote_plus(setting["psw"]),
                setting["host"],
                setting["port"],
                quote_plus(setting["name"])
                )
    else:
        raise ValueError(f"Invalid category: {category}")
    return conn_str


def parse_connection_str(conn_str: str) -> dict:
    """
    将 make_connection_str 生成的连接字符串反解析为 settings dict。

    输入示例:
      "sqlite://kv.db"
      "sqlite:///opt/data/kv.db"
      "postgres://user%40corp:p%2Fw@db.local:5432/prod"

    返回:
      {"category": "sqlite", "file": "kv.db"}
      {"category": "postgres", "usr": "user@corp", "psw": "p/w",
       "host": "db.local", "port": 5432, "name": "prod"}
    """
    if not isinstance(conn_str, str) or "://" not in conn_str:
        raise ValueError(f"Invalid conn_str: {conn_str!r}")

    category, rest = conn_str.split("://", 1)
    category = category.lower()

    # ── sqlite: 剩余部分就是文件路径 ─────────────────────
    if category == "sqlite":
        if not rest:
            raise ValueError(f"Empty sqlite file path: {conn_str!r}")
        # SQLAlchemy 用 sqlite:////abs/path 表示绝对路径，
        # 这里还原成普通的 /abs/path，便于 sqlite3/os 直接使用。
        if rest.startswith("//"):
            rest = rest[1:]
        return {"category": "sqlite", "file": rest}

    # ── postgres: usr:psw@host:port/name ─────────
    if category == "postgres":
        # usr/psw/name 已被 quote_plus 编码, 因此不含未编码的 : @ /
        m = re.fullmatch(
            r"(?P<usr>[^:@/]+):(?P<psw>[^@]*)@"
            r"(?P<host>[^:/]+):(?P<port>\d+)"
            r"/(?P<name>.+)",
            rest,
        )
        if not m:
            raise ValueError(f"Invalid {category} conn_str: {conn_str!r}")
        g = m.groupdict()
        return {
            "category": category,
            "usr":  unquote_plus(g["usr"]),
            "psw":  unquote_plus(g["psw"]),
            "host": g["host"],           # host 未编码, 原样返回
            "port": int(g["port"]),      # 转 int 便于直接用
            "name": unquote_plus(g["name"]),
        }
    raise ValueError(f"Invalid category: {category}")


async def open_database(conn: str, plugin_module: Optional[str] = None):
    """初始化连接，并为存储模块及可选的插件模块注册模型和建表。"""
    scheme, separator, _ = conn.partition("://")
    if not separator or scheme.lower() not in ("sqlite", "postgres", "postgresql", "asyncpg", "psycopg"):
        raise ValueError(f"Unsupported database scheme: {scheme if separator else ''}")

    options = {}
    if "_enable_global_fallback" in inspect.signature(Tortoise.init).parameters:
        # 每个服务进程有一个数据库，初始化和后续查询分别在不同任务中运行。
        options["_enable_global_fallback"] = True
    await Tortoise.init(
        db_url=conn,
        modules={
            'models': [__name__, plugin_module] if plugin_module else [__name__]
        },
        **options,
    )

    await Tortoise.generate_schemas(safe=True)

    # 如果是 SQLite，启用 WAL 模式并设置 busy_timeout
    if get_database_category() == "sqlite":
        await get_database_connection().execute_query("PRAGMA journal_mode=WAL;")
        await get_database_connection().execute_query("PRAGMA busy_timeout=5000;")  # 可选：等待锁超时 5 秒

    await _ensure_store_agg_column()


async def _ensure_store_agg_column() -> None:
    connection = get_database_connection()
    table = _quote_pg_ident(Store._meta.db_table)
    if get_database_category() == "postgres":
        await connection.execute_query(f'ALTER TABLE {table} ADD COLUMN IF NOT EXISTS "agg" VARCHAR(36)')
        return

    table_info = f"PRAGMA table_info({table})"
    columns = await connection.execute_query_dict(table_info)
    if any(column["name"] == "agg" for column in columns):
        return

    try:
        await connection.execute_query(f'ALTER TABLE {table} ADD COLUMN "agg" VARCHAR(36)')
    except OperationalError:
        # 另一个进程可能已在检查后添加了该列。
        columns = await connection.execute_query_dict(table_info)
        if not any(column["name"] == "agg" for column in columns):
            raise


def get_database_connection():
    return Tortoise.get_connection("default")

def get_database_category() -> str:
    conn_obj = get_database_connection()
    return conn_obj.capabilities.dialect


async def close_database():
    '''
    关闭所有数据库连接
    '''
    await Tortoise.close_connections()


def _quote_pg_ident(name: str) -> str:
    """PostgreSQL 标识符转义：双引号包裹，内部双引号翻倍"""
    return '"' + name.replace('"', '""') + '"'


# ============================================================================
# 直接 SQL 执行支持
# ============================================================================

_TABLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _check_ident(name: str) -> str:
    """表名/列名白名单校验，避免拼接 SQL 时的注入风险。"""
    if not isinstance(name, str) or not _TABLE_NAME_RE.match(name):
        raise ValueError(f"Invalid identifier: {name!r}")
    return name


def _adapt_sql(sql: str, dialect: str) -> str:
    """
    把数据库无关的 '?' 占位符适配到目标方言：
      - sqlite:   原样使用 '?'
      - postgres: '?' -> '$1', '$2', ...

    注意：本函数只做简单替换，字符串字面量里的 '?' 会被误替换。
    生产环境若 SQL 里含字面 '?'，请直接使用对应驱动的原生占位符并调用
    execute_sql(sql, params, adapt=False)。
    """
    if dialect == "sqlite":
        return sql
    if dialect == "postgres":
        counter = [0]

        def _repl(_m):
            counter[0] += 1
            return f"${counter[0]}"

        return re.sub(r"\?", _repl, sql)
    return sql


async def execute_sql(sql: str, params: Optional[list] = None,
                      adapt: bool = True) -> int:
    """
    执行一条写操作 SQL（INSERT / UPDATE / DELETE / DDL）。

    参数:
      - sql:    SQL 语句，占位符用 '?'（adapt=True 时自动适配方言）
      - params: 占位符对应的参数列表
      - adapt:  是否自动适配占位符。False 时按当前驱动的原生占位符处理

    返回:
      受影响的行数。驱动不提供时返回 -1。
    """
    conn = get_database_connection()
    dialect = get_database_category()
    if adapt:
        sql = _adapt_sql(sql, dialect)
    try:
        return await conn.execute_query(sql, params or [])
    except Exception as e:
        raise RuntimeError(f"execute_sql failed: {e}\nSQL: {sql}\nPARAMS: {params}") from e


async def select_sql(sql: str, params: Optional[list] = None,
                     adapt: bool = True) -> list:
    """
    执行 SELECT，返回 list[dict]。每行是 {列名: 值} 的字典。
    """
    conn = get_database_connection()
    dialect = get_database_category()
    if adapt:
        sql = _adapt_sql(sql, dialect)
    try:
        return await conn.execute_query_dict(sql, params or [])
    except Exception as e:
        raise RuntimeError(f"select_sql failed: {e}\nSQL: {sql}\nPARAMS: {params}") from e


async def select_one(sql: str, params: Optional[list] = None,
                     adapt: bool = True) -> Optional[dict]:
    """返回第一行 dict，无结果返回 None。"""
    rows = await select_sql(sql, params, adapt=adapt)
    return rows[0] if rows else None


async def select_value(sql: str, params: Optional[list] = None,
                       adapt: bool = True):
    """返回第一行第一列的值，无结果返回 None。"""
    row = await select_one(sql, params, adapt=adapt)
    if not row:
        return None
    return next(iter(row.values()))


async def execute_many(sql: str, params_list: list,
                       adapt: bool = True) -> int:
    """
    批量执行同一条 SQL，参数列表逐条传入。
    返回成功执行的条数。
    """
    conn = get_database_connection()
    dialect = get_database_category()
    if adapt:
        sql = _adapt_sql(sql, dialect)
    ok = 0
    for params in params_list:
        try:
            await conn.execute_query(sql, params or [])
            ok += 1
        except Exception as e:
            raise RuntimeError(
                f"execute_many failed at {ok + 1}/{len(params_list)}: {e}\n"
                f"SQL: {sql}\nPARAMS: {params}"
            ) from e
    return ok


async def execute_script(script: str) -> bool:
    """
    执行多语句 SQL 脚本（分号分隔）。
    - SQLite: 走 executescript，语义最完整
    - 其它: 按 ';' 拆分逐条执行
    """
    conn = get_database_connection()
    dialect = get_database_category()

    if dialect == "sqlite":
        # Tortoise 内部持有的 aiosqlite 连接
        raw = getattr(conn, "_connection", None)
        if raw is not None and hasattr(raw, "executescript"):
            await raw.executescript(script)
            return True

    stmts = [s.strip() for s in script.split(";") if s.strip()]
    for s in stmts:
        await execute_sql(s, adapt=False)
    return True


async def execute_sql_file(fpath: str) -> bool:
    """从文件加载并执行 SQL 脚本。"""
    if not os.path.isfile(fpath):
        raise FileNotFoundError(f"SQL file not found: {fpath}")
    with open(fpath, "r", encoding="utf-8") as f:
        script = f.read()
    return await execute_script(script)


# ---------------- 事务 ----------------
@asynccontextmanager
async def transaction(connection_name: str = "default"):
    """
    事务上下文：

        async with transaction() as tx:
            await tx.execute_query("INSERT ...", [...])
            await tx.execute_query("UPDATE ...", [...])
        # 正常退出自动 commit，异常自动 rollback
    """
    async with in_transaction(connection_name) as tx:
        yield tx


# ---------------- 元数据 ----------------
async def list_tables() -> list:
    """返回当前数据库中的所有表名。"""
    dialect = get_database_category()
    if dialect == "sqlite":
        rows = await select_sql(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    elif dialect == "postgres":
        rows = await select_sql(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() ORDER BY table_name"
        )
    else:
        return []
    return [next(iter(r.values())) for r in rows]


async def table_exists(name: str) -> bool:
    """判断表是否存在。"""
    _check_ident(name)
    tables = await list_tables()
    return name in tables


async def describe_table(name: str) -> list:
    """返回表的列信息（list[dict]，字段随方言而异）。"""
    _check_ident(name)
    dialect = get_database_category()
    if dialect == "sqlite":
        return await select_sql(f"PRAGMA table_info('{name}')")
    if dialect == "postgres":
        return await select_sql(
            "SELECT column_name, data_type, is_nullable "
            "FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ? "
            "ORDER BY ordinal_position",
            [name],
        )
    return []


# ============================================================================
# 销毁数据库
# ============================================================================

async def _drop_postgres_database(host, port, usr, psw, name):
    # 连到默认的 postgres 管理库
    conn = await asyncpg.connect(
        host=host, port=port,
        user=usr, password=psw,
        database="postgres",
    )
    try:
        # 先终止目标库上的其他连接
        await conn.fetch(
            "SELECT pg_terminate_backend(pid) "
            "FROM pg_stat_activity "
            "WHERE datname = $1 AND pid <> pg_backend_pid()",
            name,
        )
        # 删除数据库
        await conn.execute(
            f"DROP DATABASE IF EXISTS {_quote_pg_ident(name)}"
        )
    finally:
        await conn.close()


def _drop_sqlite_database(file):
    files_to_delete = [file, f"{file}-shm", f"{file}-wal"]
    for fname in files_to_delete:
        if os.path.exists(fname):
            os.remove(fname)


async def drop_database(conn: str):

    await IOLoop.current().run_in_executor(None, backup_database, conn)

    setting = parse_connection_str(conn)
    if "category" not in setting:
        raise ValueError(f"Miss category parameter in setting {setting}")
    category = setting["category"]

    try:
        await close_database()
    except Exception:
        pass

    if category == "sqlite":
        if "file" not in setting:
            raise ValueError("Miss file parameter in setting")
        _drop_sqlite_database(setting["file"])
        return

    elif category == "postgres":

        required = ["usr", "psw", "host", "port", "name"]
        missing = [k for k in required if k not in setting]
        if missing:
            raise ValueError(f"Miss parameter: {missing}")

        host = setting["host"]
        port = int(setting["port"])
        usr = setting["usr"]
        psw = setting["psw"]
        dbname = setting["name"]

        await _drop_postgres_database(host, port, usr, psw, dbname)
    else:
        raise ValueError(f"Invalid category: {category}")


async def checkpoint_database():
    conn_obj = Tortoise.get_connection("default")
    if conn_obj.capabilities.dialect == "sqlite":
        await conn_obj.execute_query("PRAGMA wal_checkpoint(TRUNCATE);")


# ============================================================================
# 备份数据库
# ============================================================================

def _backup_sqlite_database(file: str, outfile: str = None) -> bool:
    """
    用 sqlite3 CLI 的 .backup 命令备份 SQLite 数据库。

    - .backup 使用 SQLite 的在线备份 API，自动合并 WAL 中的未合并数据
    - 备份期间不阻塞其他连接
    - 目标文件不存在则创建，存在则覆盖

    参数:
      - file:    源数据库路径
      - outfile: 输出文件，默认 f"{file}.bak"

    返回:
      - True  备份成功
      - False 源文件不存在（没什么可备份）
      - 异常  sqlite3 执行失败
    """
    if not os.path.exists(file):
        return False

    if outfile is None:
        outfile = f"{file}.{_timestamp()}"

    # 通过 stdin 传 .backup，避免命令行的引号/空格解析问题
    result = subprocess.run(
        ["sqlite3", file],
        input=f".backup '{outfile}'\n".encode(),
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"sqlite3 backup failed: {result.stderr.decode(errors='replace')}"
        )

    return True


def _backup_postgres_database(host, port, usr, psw, name, outfile: str = None) -> bool:
    """
    用 pg_dump 备份 PostgreSQL 数据库。
    需要安装 > sudo apt install postgresql-client
    参数:
      - host/port/usr/psw/name: 连接参数
      - outfile: 输出文件，默认 f"{name}.sql.bak"

    返回: True 成功 / 失败抛 RuntimeError
    """
    if outfile is None:
        outfile = f"{name}.{_timestamp()}.sql"

    # pg_dump 从环境变量 PGPASSWORD 读密码，避免命令行泄露
    env = os.environ.copy()
    env["PGPASSWORD"] = psw

    cmd = [
        "pg_dump",
        "-h", host,
        "-p", str(port),
        "-U", usr,
        "-F", "p",          # 纯文本 SQL 格式
        "-f", outfile,      # 直接写文件
        "--no-owner",       # 不带 owner
        "--no-privileges",  # 不带 GRANT
        name,
    ]
    result = subprocess.run(cmd, env=env, capture_output=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(
            f"pg_dump failed: {result.stderr.decode(errors='replace')}"
        )

    return True


def backup_database(conn: str, outfile: str = None) -> bool:
    setting = parse_connection_str(conn)
    if "category" not in setting:
        raise ValueError(f"Miss category parameter in setting {setting}")
    category = setting["category"]

    if category == "sqlite":
        if "file" not in setting:
            raise ValueError("Miss file parameter in setting")
        return _backup_sqlite_database(setting["file"], outfile)

    if category != "postgres":
        raise ValueError(f"Invalid category: {category}")

    required = ["usr", "psw", "host", "port", "name"]
    missing = [k for k in required if k not in setting]
    if missing:
        raise ValueError(f"Miss parameter: {missing}")

    host = setting["host"]
    port = int(setting["port"])
    usr = setting["usr"]
    psw = setting["psw"]
    dbname = setting["name"]

    return _backup_postgres_database(host, port, usr, psw, dbname, outfile)


# ============================================================================
# 模型定义
# ============================================================================

# 有键模型
# id: 自定义字符串或UUID/GUID标准字符串
class IdentifiedModel(models.ModelMeta):
    def __new__(cls, name, bases, attrs):
        if "id" not in attrs:
            attrs['id'] = fields.CharField(max_length=36, pk=True)
        if '__str__' not in attrs:
            def auto_str(self):
                return f"{name}({self.id})"
            attrs['__str__'] = auto_str
        return super().__new__(cls, name, bases, attrs)


# 层次模型
class TieredModel(IdentifiedModel):
    def __new__(cls, name, bases, attrs):

        meta_class = attrs.get("Meta")
        fk_mapping = getattr(meta_class, "fk_mapping", {}) if meta_class else {}

        # acquire app lablel
        app_label = getattr(meta_class, "app", "models") if meta_class else "models"

        # reference parent
        if "parent" not in attrs and "parent" not in fk_mapping:
            attrs['parent'] = fields.ForeignKeyField(
                f"{app_label}.{name}",  # like "models.XXXModel"
                null=True,
                on_delete=fields.SET_NULL,
                related_name="+",               # No reverse access
            )

        # handle fields in fk_mapping
        for field_name, related_model in fk_mapping.items():
            if field_name not in attrs:
                attrs[field_name] = fields.ForeignKeyField(
                    related_model,
                    null=True,
                    on_delete=fields.SET_NULL,
                )

        return super().__new__(cls, name, bases, attrs)


# 状态模型
# 一行一个键：id 就是键（主键由 IdentifiedModel 提供）。
# 表名在服务启动时由 set_store_table() 设为 t_<服务标识>，
# 因此每个服务实例在共用的 <cluster>.db 里都有自己的一张状态表。
# value 有两种含义，按数据形状识别，不使用任何保留键：
#   1) 服务配置行：对于 Administrator 服务，value 是子服务的配置数据，id 为子服务标识；由 Administrator 服务创建子服务时写入
#   2) 普通状态行：对于其他服务，value 是任意 JSON 状态，id 就是状态键；由服务自己读写
class Store(models.Model, metaclass=IdentifiedModel):
    agg = fields.CharField(max_length=36, null=True)
    value = fields.JSONField(null=True)                 # 状态值

    class Meta:
        # 服务启动时由 set_store_table() 改为 t_<服务标识>。
        table = "t_store"

    @classmethod
    async def getAggs(cls) -> list:
        """返回去重后的 agg 列表，包含已有记录中的 None。"""
        return await cls.all().distinct().values_list("agg", flat=True)

    @classmethod
    async def getValues(cls, agg=None) -> dict:
        """按 agg 返回键值，默认只返回 agg 为 None 的记录。"""
        _logger.info(f"getValues BEG table={cls._meta.db_table}")
        try:
            models = await cls.filter(agg=agg)
            rt = {m.id: m.value for m in models}
            _logger.info(f"getValues END {len(rt)}")
            return rt
        except Exception as e:
            _logger.error(f"getValues EXP: {e}")
            return {}

    @classmethod
    async def getValue(cls, id: str):
        """取一个键的值。"""
        _logger.info(f"getValue BEG id={id}")
        if not id:
            _logger.warning("getValue: empty id")
            return None
        try:
            model = await cls.get_or_none(id=id)
            if model is None:
                _logger.info(f"getValue END {id} no-hit")
                return None
            _logger.info(f"getValue END {id} type={type(model.value).__name__}")
            return model.value
        except Exception as e:
            _logger.error(f"getValue EXP {id}: {e}")
            return None

    @classmethod
    async def checkId(cls, id: str) -> bool:
        """判断指定的状态键是否存在。"""
        if not id:
            return False
        return await cls.filter(id=id).exists()

    @classmethod
    async def addValue(cls, id: str, value, agg=None) -> bool:
        """新增一个键值；键已存在时不覆盖并返回 False。"""
        _logger.info(f"addValue BEG id={id} type={type(value).__name__}")
        if not id:
            _logger.warning("addValue: empty id")
            return False
        try:
            await cls.create(
                id=id,
                value=value,
                agg=agg,
            )
            _logger.info(f"addValue END {id} created")
            return True
        except Exception as e:
            _logger.error(f"addValue EXP {id}: {e}")
            return False

    @classmethod
    async def updateValue(cls, id: str, value) -> bool:
        """更新已有键的值，键不存在时返回 False。"""
        _logger.info(f"updateValue BEG id={id} type={type(value).__name__}")
        if not id:
            _logger.warning("updateValue: empty id")
            return False
        try:
            updated = await cls.filter(id=id).update(value=value)
            if not updated:
                _logger.info(f"updateValue END {id} no-hit")
                return False
            _logger.info(f"updateValue END {id} updated")
            return True
        except Exception as e:
            _logger.error(f"updateValue EXP {id}: {e}")
            return False

    @classmethod
    async def delValue(cls, id: str) -> bool:
        """删除一个键值。"""
        _logger.info(f"delValue BEG id={id}")
        if not id:
            _logger.warning("delValue: empty id")
            return False
        try:
            deleted = await cls.filter(id=id).delete()
            if not deleted:
                _logger.info(f"delValue END {id} no-hit")
                return False
            _logger.info(f"delValue END {id} deleted")
            return True
        except Exception as e:
            _logger.error(f"delValue EXP {id}: {e}")
            return False


def set_store_table(service_id: str) -> str:
    """把状态模型的表名设为 t_<service_id>（插件实例的名字）。

    每个服务进程启动时调用一次，必须在 Tortoise.init/generate_schemas 之前，
    这样同一个 <cluster>.db 里每个服务实例各有自己的一张状态表。
    """
    if not service_id:
        raise ValueError("service_id must not be empty")
    table = f"t_{service_id}"
    Store._meta.db_table = table
    return table


_CONFIG_DEFAULTS = {
    "plugin": "",
    "host": "",
    "port": 0,
    "access": "",
    "parent": "",
    "log": False,
    "severity": "info",
    "ssl": False,
    "certfile": "",
    "keyfile": "",
    "additional": "",
}

_CONFIG_FIELDS = tuple(Config._fields)


def is_config_data(value) -> bool:
    """判断 value 是否为服务配置数据（按字段形状识别，不依赖保留键）。"""
    return isinstance(value, dict) and all(name in value for name in _CONFIG_FIELDS)


def config_to_dict(config: Config) -> dict:
    """把服务配置元组转成可写入 JSON 数据。"""
    if not isinstance(config, Config):
        raise TypeError(f"Expected Config instance, got {type(config)}")
    data = config._asdict()
    for name, default in _CONFIG_DEFAULTS.items():
        if data.get(name) is None:
            data[name] = default
    if not data.get("id"):
        raise ValueError("Config.id must not be empty")
    return data


def value_to_config(value) -> Config:
    """把服务配置值还原成 Config 元组。"""
    if not is_config_data(value):
        raise TypeError(f"Expected config data, got {type(value)}")
    kwargs = {}
    for name in Config._fields:
        v = value.get(name)
        if v is None:
            v = _CONFIG_DEFAULTS.get(name, "")
        kwargs[name] = v
    return Config(**kwargs)

def _timestamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%d%H%M%S")
