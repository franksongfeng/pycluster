# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.

import tornado.escape
import requests
from requests.exceptions import RequestException

import queue
import time
import datetime
import json
import os
import shutil
import sys
import base64
import signal
import io
import mimetypes
import urllib.parse
import typing
import ssl
import tempfile
import zipfile
import socket
import subprocess
import re
import importlib
import pkgutil
import inspect
import hashlib
from collections import deque


# better than getCurTimeStr
def getCurMSecTimeStr():
    return str(datetime.datetime.now())


def getCurMSecTimeISOStr(utc=False, offset_seconds=0):
    if utc and offset_seconds:
        now_offset = datetime.datetime.utcnow() + datetime.timedelta(seconds=offset_seconds)
    elif utc and not offset_seconds:
        now_offset = datetime.datetime.utcnow()
    elif not utc and offset_seconds:
        now_offset = datetime.datetime.now() + datetime.timedelta(seconds=offset_seconds)
    else:
        now_offset = datetime.datetime.now()
    return now_offset.isoformat()


def getMSecStr():
    now = datetime.datetime.now()
    return "{}:{}:{}.{}".format(now.hour, now.minute, now.second, now.microsecond)


def getCurTimeStr():
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time()))


def getCurTimeStrOffset(offset_seconds):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + offset_seconds))


def getCurDateTimeOffset(offset_seconds):
    return datetime.datetime.fromtimestamp(time.time() + offset_seconds)


def getTimeStrWithOffset(tm_str, offset_seconds):
    if offset_seconds == 0:
        return tm_str
    else:
        return time.strftime("%Y-%m-%d %H:%M:%S",
                             time.localtime(
                                 time.mktime(
                                     time.strptime(
                                         tm_str,
                                         "%Y-%m-%d %H:%M:%S"))
                                 + offset_seconds))


def getTimeFromStr(tm_str):
    return time.strptime(tm_str, "%Y-%m-%d %H:%M:%S")


def getDatetimeStr(d):
    return d.strftime("%Y-%m-%d %H:%M:%S")


def convertTime2Datetime(t):
    return datetime.datetime(*t[:6])


def getCurDateTimeMS():
    return datetime.datetime.now()


def getCurDateTimeNMS():
    return convertTime2Datetime(time.localtime(time.time()))


def getElapseTime(start):
    return time.time() - start


def parse_datetime(time_str):
    return convertTime2Datetime(getTimeFromStr(time_str))


def getFirstOne(seq, ifEmpty=None):
    return seq[0] if seq else ifEmpty


def getListPartition(lst, lmt):
    if lmt == 0:
        return [lst]
    elif len(lst) <= lmt:
        return [lst]
    else:
        import math
        cnt = math.ceil(len(lst) / lmt)
        return [lst[i * lmt:(i + 1) * lmt] for i in range(cnt)]


def makeRootUrl(scheme, host, port):
    return "{}://{}:{}/".format(scheme, host, port)


def runCoroutines(c_list):
    import tornado.ioloop
    ioloop = tornado.ioloop.IOLoop.current()
    for c in c_list:
        if isinstance(c[0], int) or isinstance(c[0], float):
            ioloop.add_timeout(c[0], *c[1:])
        else:
            ioloop.add_callback(*c)
    ioloop.start()
    ioloop.close()


def suicide():
    os.kill(os.getpid(), signal.SIGTERM)


def getWorkDir():
    return os.getcwd()


def runPy(dir, script):
    subprocess.Popen(
        args="python3 {}".format(script),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        shell=True,
        cwd=dir,
        env=None)


# return 0 if succeed
def runCmd(cmdstr):
    return subprocess.call(
        args=cmdstr.split(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        shell=False,
        timeout=None)


def runShell(cmdstr, blocked=False):
    # return CompletedProcess(args: str, returncode: int, stdout: bytes, stderr: bytes)
    if blocked:
        return subprocess.run(
            args=cmdstr,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=True)
    else:
        return subprocess.run(
            args=cmdstr,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=True)


def runProc(fun, args=None):
    import multiprocessing
    if args != None:
        multiprocessing.Process(target=fun, args=args).start()
    else:
        multiprocessing.Process(fun).start()


def encript(raw_str, type):
    import hashlib
    if type == "md5":
        hl = hashlib.md5()
    elif type == "sha256":
        hl = hashlib.sha256()
    hl.update(raw_str.encode("utf-8"))
    res = hl.hexdigest()
    return res


def get_public_ip(timeout=5):
    services = [
        "https://ifconfig.me/ip",
        "https://ipinfo.io/ip",
        "https://checkip.amazonaws.com",
        "https://icanhazip.com"
    ]
    for url in services:
        try:
            response = requests.get(url, timeout=timeout)
            if response.status_code == 200:
                ip = response.text.strip()
                if len(ip) >= 7 and '.' in ip or ':' in ip:
                    return ip
        except RequestException:
            continue
    return None

def start_background_process(command):
    try:
        proc = subprocess.Popen(
            command,
            shell=False
        )
        time.sleep(1) # need a delay for other request
        # the next is just for sudo
        # return os.popen(f"pgrep -P {proc.pid}").read().strip()
        return proc.pid
    except Exception as e:
        print("exception in start_background_process: {}".format(str(e)))
        return None

def is_port_used(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(('127.0.0.1', port)) == 0

def sha256_encrypt(input_str):
    # create an sha256 object
    sha_signature = hashlib.sha256(input_str.encode()).hexdigest()
    return sha_signature

# file type list:
# =============================================================================
# .txt: text/plain
# .csv: text/csv
# .css: text/css
# .html:text/html
# .java:text/x-java
# .jar: text/java-archive
# .js:  text/javascript
# .py:  text/x-python
# .c:   text/x-csrc
# .cpp: text/x-c++src
# .pas: text/x-pascal
# .pl:  text/x-perl
# .h:   text/x-chdr
# .hpp: text/x-c++hdr
# .sh:  text/x-sh
# .csh: text/x-csh
# .md:  text/markdown
# .xml: application/xml
# .wsdl:application/xml
# .pyc: application/x-python-code
# .pyo: application/x-python-code
# .pdf: application/pdf
# .hdf: application/x-hdf
# .tar: application/tar
# .gz:  application/tar
# .tgz: application/tar
# .zip: application/zip
# .rar: application/rar
# .7z:  application/x-7z-compressed
# .exe: application/x-msdos-program
# .dll: application/x-msdos-program
# .o:   application/x-object
# .a:   application/octet-stream
# .so:  application/octet-stream
# .torrent: application/x-bittorrent
# .gif: image/gif
# .png: image/png
# .jpg: image/jpeg
# .avi: video/x-msvideo
# .mpeg:video/mpeg
# .mp4: video/mp4
# .mp3: audio/mpeg
# .wav: audio/x-wav
def get_file_type(filename):
    ftype = mimetypes.guess_type(filename)[0]
    return ftype if isinstance(ftype, str) else ""

# filenames is like
# {"<K1>": ["<File Path1>"], ...}
# return docs like
# {
#     "<K1>": [
#         {
#             "filename": "<File Path1>",
#             "content_type": "<File Type>",
#             "body": b"..."
#         }
#     ],
#     ...
# }
def make_docs(filenames):
    def get_content_type(filename):
        return get_file_type(filename) if get_file_type(filename) else ''

    def read_file(filename):
        if os.path.isfile(filename):
            with open(filename, "rb") as source:
                return source.read()
        else:
            return r''

    return {
        key: [
            {
                "filename": os.path.basename(fn),
                "content_type": get_content_type(fn),
                "body": read_file(fn)
            }
            for fn in filenames[key]
        ]
        for key in filenames
    }


def make_data_uri(filename, use_base64=True):
    with open(filename, 'rb') as f:
        bdata = f.read()
        # import chardet
        # res_det = chardet.detect(bdata)
        # if "encoding" in res_det and (res_det['encoding'] == "utf-8" or res_det['encoding'] == "ascii"):
        file_type = get_file_type(filename)
        if file_type:
            if use_base64:
                b64data = base64.b16encode(bdata)
                data_uri = "data:{};base64,{}".format(file_type, b64data.decode())
            else:
                data_uri = "data:{};{}".format(file_type, bdata)
            return data_uri
        else:
            return None


# return like {"content_type": "text/plain", "base64": False, "data": ""}
def parse_data_uri(data_uri):
    assert isinstance(data_uri, str) and data_uri[:5] == "data:"
    [_, d] = data_uri.split(':')
    [fmt, da] = d.split(',')
    if fmt:
        res = dict()
        if ';' in fmt:
            [fmt1, fmt2] = fmt.split(';')
            res["content_type"] = fmt1
            res["base64"] = (fmt2.lower() == "base64")
        else:
            res["content_type"] = fmt
            res["base64"] = False
        res["data"] = da
        return res
    else:
        # undefined data
        return {}

def make_multipart_form(boundary, args, docs):
    def write_line_into_buf(buf, *args):
        for x in args:
            if isinstance(x, str):
                buf.write(x.encode())
            else:
                buf.write(x)
        buf.write(b"\r\n")

    buf = io.BytesIO()
    if docs:
        for key in docs:
            for fs in docs[key]:
                filename = fs['filename']
                body = fs['body']
                content_type = fs['content_type']
                write_line_into_buf(buf, '--', boundary)
                write_line_into_buf(buf, 'Content-Disposition: form-data; name="{}"; filename="{}"'.format(key, filename))
                write_line_into_buf(buf, 'Content-Type: {}'.format(content_type))
                write_line_into_buf(buf)
                write_line_into_buf(buf, body)

    if args:
        for key in args:
            write_line_into_buf(buf, '--', boundary)
            write_line_into_buf(buf, 'Content-Disposition: form-data; name="{}"'.format(key))
            write_line_into_buf(buf)
            write_line_into_buf(buf, args[key][0])

    write_line_into_buf(buf, '--', boundary, '--')

    return buf.getvalue()


# args is dict like {"v1": [b"xyz"]}
# docs is dict like {"file": [{"filename": "xFEs3r8w.html", "body": b"....", "content_type": "text/html"}]
# !! the key "file" is fixed in docs!!
def make_multipart_request(args, docs):
    boundary = "----FormBoundary6ebd851a13baed30"
    body = make_multipart_form(tornado.escape.utf8(boundary), args, docs)
    headers = {
        "Content-Type": "multipart/form-data; boundary={}".format(boundary),
        "Content-Length": str(len(body))
    }
    return headers, body

def parse_reply(res):
    ct = res.headers.get_list('Content-Type')[0]
    if ct == "application/json":            
        rdata = res.body.decode()
        return json.loads(rdata)
    elif ct == "application/octet-stream":
        cd = res.headers.get_list('Content-Disposition')[0]
        # cd is like 'attachment; filename=...'
        fname = cd.split('=')[1].strip()
        fdata = res.buffer.read()
        return fdata, fname
    else:
        return res.body

def parse_net_url(fq_url):
    uo = urllib.parse.urlparse(fq_url)
    return uo.netloc


def timespan(func):
    def wrapper(*args, **kwargs):
        t1 = time.time()
        res = func(*args, **kwargs)
        t2 = time.time()
        print("{} took seconds {}".format(func, t2-t1))
        return res
    return wrapper


def getCurUTCTimeStr():
    dt = datetime.datetime.utcnow()
    return datetime.datetime.utcfromtimestamp(
        time.mktime(
            time.strptime(
                dt.strftime('%Y-%m-%d %H:%M:%S'), '%Y-%m-%d %H:%M:%S'
            )
        )
    ).strftime('%Y-%m-%dT%H:%M:%SZ')


def rshift_strs(strs, n):
    return strs.replace("\n", "\n" + " " * n)


def save_data_to_file(bdata, filename):
    with open(filename, 'wb') as f:
        f.write(bdata)
        return True


def read_data_from_file(filename):
    with open(filename, 'rb') as f:
        return f.read()


def read_text_file(filename):
  with open(filename, "r", encoding="utf-8") as file:
      return file.read()


def kill_process_on_port(port):
    cmdstr = "ps -ef|grep python3|grep %s|%s" % (port, "awk '{print $2;}'")
    result = subprocess.run(
        args=cmdstr,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=True)
    if result.returncode == 0:
        res_str = result.stdout.decode()
        pids = res_str.split()
        if len(pids) > 2:
            for p in pids[:2]:
                os.system("kill -9 %s" % p)
            return True
        else:
            return False
    else:
        print("stderr: {}".format(result.stderr))
        return False



def is_descendant_cls(cls, base_cls_name):
    """
    判断 cls 是否是名为 base_cls_name 的类的派生类（不含 cls 自身）。
    按 __name__ 匹配，可跨模块匹配任意同名基类。
    """
    if not inspect.isclass(cls):
        return False
    return any(
        getattr(base, "__name__", None) == base_cls_name
        for base in cls.__mro__[1:]
    )


# @lru_cache(maxsize=256)
def get_similar_cls(mod, base_cls_name, kind=2):
    """
    在 mod 模块中搜索并返回第一个匹配的类。

    参数
    ----
    mod : str | module
        模块名（如 'pycluster.plugins.administrator'）或已导入的模块对象。
    base_cls_name : str
        目标类名（kind=0）、基类名（kind=1），或两者（kind=2）。
    kind : int
        0 - 类名 == base_cls_name
        1 - 类是 base_cls_name 的派生类（不含自身）  ← 找插件类用这个
        2 - 二者之一（默认）

    返回
    ----
    type | None
        匹配到的类对象；模块导入失败或没有匹配时返回 None。
    """
    # ---- 参数校验：错的参数应该立刻炸，而不是静默返回 None ----
    if not isinstance(base_cls_name, str) or not base_cls_name:
        raise ValueError("base_cls_name 必须是非空字符串，得到 %r" % (base_cls_name,))
    if kind not in (0, 1, 2):
        raise ValueError("kind 必须是 0/1/2，得到 %r" % (kind,))

    print("get_similar_cls BEG mod=%r base=%r kind=%d",
                 mod, base_cls_name, kind)

    # ---- 1. 导入模块：只把 ImportError 当"合理失败"，其它异常让它冒泡 ----
    try:
        mod_obj = importlib.import_module(mod) if isinstance(mod, str) else mod
    except ImportError as e:
        print("导入模块 %r 失败: %s", mod, e)
        return None

    if not inspect.ismodule(mod_obj):
        raise TypeError(
            "mod 必须是模块对象或模块名字符串，得到 %s"
            % type(mod_obj).__name__
        )
    mod_name = getattr(mod_obj, "__name__", str(mod))

    # ---- 2. 收集候选类 ----
    candidates = [obj for _, obj in inspect.getmembers(mod_obj, inspect.isclass)]
    if not candidates:
        print("模块 %r 中没有任何类", mod_name)
        return None

    # ---- 3. 按 kind 过滤 ----
    def _match(cls):
        name_hit = cls.__name__ == base_cls_name
        if kind == 0:
            return name_hit
        desc_hit = is_descendant_cls(cls, base_cls_name)
        if kind == 1:
            return desc_hit
        return name_hit or desc_hit

    matched = [c for c in candidates if _match(c)]
    if not matched:
        print(
            "模块 %r 中未找到 base_cls_name=%r 的匹配类 (kind=%d)",
            mod_name, base_cls_name, kind,
        )
        return None

    # ---- 4. 优先级排序：名字精确匹配 > 直接子类 > 间接子类 ----
    def _priority(cls):
        if cls.__name__ == base_cls_name:
            return 0
        if any(getattr(b, "__name__", None) == base_cls_name
               for b in cls.__bases__):
            return 1
        return 2

    matched.sort(key=lambda c: (_priority(c), c.__name__))
    result = matched[0]

    print("get_similar_cls END Found %s -> %r", base_cls_name, result)
    return result


def is_module_available(module_name):
    try:
        return importlib.util.find_spec(module_name) is not None
    except ModuleNotFoundError:
        return False

def import_package_modules(package_path):
    package = importlib.import_module(package_path)
    for _, module_name, _ in pkgutil.iter_modules(package.__path__):
        full_name = f"{package_path}.{module_name}"
        module = importlib.import_module(full_name)
        globals()[full_name] = module


def get_loaded_mods():
    return list(sys.modules.keys())


def path_to_pkg(path):
    without_extension = path.replace('.py', '')
    return without_extension.replace('/', '.')

def pkg_to_path(mod):
    path = mod.replace('.', '/')
    return f"{path}.py"

def delete_file(file):
    if os.path.isfile(file):
        os.remove(file)

def delete_dir(dir):
    if os.path.exists(dir):
        shutil.rmtree(dir)

def delete_entries(entries):
    for entry in entries:
        if os.path.isfile(entry):
            delete_file(entry)
        else:
            delete_dir(entry)

def search_list_of_dict(l, k, v):
    for e in l:
        if k in e and e[k] == v:
            return e

def tail_file(file_path, n):
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            return ''.join(deque(f, maxlen=n))
    except FileNotFoundError:
        print(f"文件 {file_path} 不存在")
        return ""
    except Exception as e:
        print(f"读取文件出错: {e}")
        return ""

def filter_logs(log_file, hours, tz=None):
    if hours <= 0:
        raise ValueError("hours must be positive")

    # 明确时区：tz=None 表示用本地时间；传 datetime.timezone.utc 表示日志是 UTC
    now = datetime.datetime.now(tz)
    cutoff = now - datetime.timedelta(hours=hours)

    ts_pattern = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})')
    fmt = '%Y-%m-%d %H:%M:%S'

    dir_name = os.path.dirname(os.path.abspath(log_file))
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, prefix='.filter_')
    try:
        with open(log_file, 'r', encoding='utf-8',
                  errors='surrogateescape', newline='') as src, \
             os.fdopen(fd, 'w', encoding='utf-8',
                       errors='surrogateescape', newline='') as dst:

            keep = True  # 文件开头无时间戳的行默认保留
            for line in src:                      # 流式，不整文件入内存
                m = ts_pattern.match(line)
                if m:
                    try:
                        ts = datetime.datetime.strptime(m.group(1), fmt)
                        if tz is not None:
                            ts = ts.replace(tzinfo=tz)
                        keep = ts >= cutoff
                    except ValueError:
                        keep = True                # 格式错，保守保留
                if keep:
                    dst.write(line)                # 续行跟随主行

        # 保留原文件权限，再原子替换
        os.chmod(tmp_path, os.stat(log_file).st_mode)
        os.replace(tmp_path, log_file)
    except BaseException:
        os.unlink(tmp_path)
        raise

def zip_folder(folder_path, output_path, excluded_subdirs):
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    
    with zipfile.ZipFile(output_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk(folder_path):
            dirs[:] = [d for d in dirs if d not in excluded_subdirs]
            
            for file in files:
                file_path = os.path.join(root, file)
                arcname = os.path.relpath(file_path, start=os.path.dirname(folder_path))
                zipf.write(file_path, arcname)



# the result is ssl.SSLContext object
# it can be applied for ssl_options, a parameter  of tornado's client.fetch
# cert_file can be file path or file text containing certificate and private key
def getSSLContextSimple(cert_file):
    if os.path.isfile(cert_file):
        context = ssl.SSLContext(ssl.PROTOCOL_SSLv23)
        context.verify_mode = ssl.VERIFY_DEFAULT
        context.load_cert_chain(certfile=cert_file)
        return context
    else:
        fd, filepath = tempfile.mkstemp()
        try:
            with os.fdopen(fd, "wb") as fp:
                fp.write(cert_file.encode())
            return getSSLContextSimple(filepath)
        finally:
            try:
                os.unlink(filepath)
            except OSError:
                pass


def getSSLOptions(certfile, keyfile, ca_certs=None):
    if os.path.isfile(certfile) and os.path.isfile(keyfile):
        ssl_opts = {
            "certfile": certfile,
            "keyfile": keyfile
        }
        if ca_certs and os.path.isfile(ca_certs):
            ssl_opts["cert_reqs"] = ssl.CERT_REQUIRED
            ssl_opts["ca_certs"] = ca_certs
        return ssl_opts

def getSSLContext(certfile, keyfile, ca_certs=None):
    if os.path.isfile(certfile) and os.path.isfile(keyfile):
        ssl_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ssl_ctx.load_cert_chain(certfile=certfile, keyfile=keyfile)
        # Optional: Require client certificates
        if ca_certs and os.path.isfile(ca_certs):
            ssl_ctx.verify_mode = ssl.CERT_REQUIRED
            ssl_ctx.load_verify_locations(ca_certs)  # CA to verify client certs
        else:
            ssl_ctx.verify_mode = ssl.CERT_NONE
        return ssl_ctx


def trim_code(code):
    if not code:
        return code
    
    lines = code.split('\n')

    while lines and not lines[0].strip():
        lines.pop(0)
    
    while lines and not lines[-1].strip():
        lines.pop()
    
    if not lines:
        return ""

    min_indent = float('inf')
    for line in lines:
        if line.strip():
            leading_spaces = len(line) - len(line.lstrip())
            min_indent = min(min_indent, leading_spaces)
    
    if min_indent == float('inf'):
        return code

    trimmed_lines = []
    for line in lines:
        if len(line) > min_indent:
            trimmed_lines.append(line[min_indent:])
        else:
            trimmed_lines.append(line.lstrip())
    
    return '\n'.join(trimmed_lines)


def wait_port_sync(port, host="127.0.0.1", timeout=120, interval=0.5):

    """同步探测 TCP 端口是否可连接，简单粗暴"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1):
                return True
        except OSError:
            pass
        time.sleep(interval)
    return False


# add serialization support on python datetime/bytes/function type
# usage: json.dumps(s, cls=JSONEncoderWDT)
class JSONEncoderWDT(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, datetime.datetime):
            return obj.strftime('%Y%m%dT%H:%M:%S')
        elif isinstance(obj, bytes):
            return str(obj, encodings='utf-8')
        elif isinstance(obj, typing.types.FunctionType):
            return str(obj)
        elif isinstance(obj, queue.Queue):
            return str(obj)
        else:
            return json.JSONEncoder.default(self, obj)


class Singleton(type):
    _instance = {}

    def __call__(cls, *args, **kwargs):
        if cls not in Singleton._instance:
            Singleton._instance[cls] = type.__call__(cls, *args, **kwargs)
        return Singleton._instance[cls]


class Sole(type):
    _instance = None

    def __call__(cls, *args, **kwargs):
        if not cls._instance:
            cls._instance = super(Sole, cls).__call__(*args, **kwargs)
        return cls._instance
