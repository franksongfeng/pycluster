# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.
import json
import os

import tornado.httpclient

from xspawner.misc import get_file_type, make_multipart_request, parse_reply


def uploadSyncFile(url, filename, fargs):
    if os.path.isfile(filename):
        with open(filename, "rb") as f:
            return postSyncForm(url, f.read(), os.path.basename(filename), fargs)


def downloadSyncFile(url, fargs, fdir="."):
    res = postSyncJson(url, fargs)
    if res:
        fdata, fname = res
        with open(f"{fdir}/{fname}", "wb") as f:
            f.write(fdata)


def postSyncJson(url, jdata):
    headers = {"Content-Type": "application/json"}
    body = json.dumps(jdata)
    return postSync(url, headers, body)


def postSyncForm(url, fdata, fname, fargs=None):
    args = {key: [str(value).encode()] for key, value in (fargs or {}).items()}
    docs = {
        "file": [
            {
                "filename": fname,
                "body": fdata,
                "content_type": get_file_type(fname),
            }
        ]
    } if fdata or fname else {}
    headers, body = make_multipart_request(args, docs)
    return postSync(url, headers, body)


def postSync(url, headers, body):
    client = tornado.httpclient.HTTPClient()
    try:
        res = client.fetch(url, method="POST", headers=headers, body=body)
        if res.code == 200:
            return parse_reply(res)
    except Exception as e:
        print("Exception {}:{}".format(e.__class__.__name__, e))
    finally:
        client.close()
