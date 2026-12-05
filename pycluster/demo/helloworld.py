# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.

from pycluster.pycluster import Manager, ApiHandler #NOQA

class Helloworld(Manager):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    @ApiHandler.route("/")
    def _(self, headers: dict, data: dict):
        return "hello, world!"