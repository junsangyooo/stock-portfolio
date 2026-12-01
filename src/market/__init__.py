"""Market data: what is read through the gateway (source/stockinfo_source.py),
the one source the gateway does not cover yet (source/dart_source.py), and
this app's own stores (store/).

Deliberately does NOT import its subpackages. Reading a stored row should not
pull in the gateway client: import what you need explicitly,
``from ..market.store import theme_store``.
"""
