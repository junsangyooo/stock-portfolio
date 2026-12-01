"""Market data: the gateway (gateway.py) and what is read through it, the
few sources the gateway does not cover yet (source/), and this app's own
stores (store/).

Deliberately does NOT import its subpackages. Reading a stored row should not
pull in yfinance or the gateway client: import what you need explicitly,
``from ..market.store import theme_store``.
"""
