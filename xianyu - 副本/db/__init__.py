# 数据库包：门面与各域模块统一放在 db/ 下，对外暴露 db_manager
from .db_manager import db_manager

__all__ = ['db_manager']
