from aiogram import Router

from crm_bot.handlers import client


def build_routers() -> list[Router]:
    return [client.build_router()]
