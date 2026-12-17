from aiogram import Router

from crm_bot.handlers import admin, client


def build_routers() -> list[Router]:
    # admin first: its filter lets only the master through, the rest falls to client
    return [admin.build_router(), client.build_router()]
