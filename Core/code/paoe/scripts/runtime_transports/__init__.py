"""Runtime-side delivery transports behind ``runtime_injection``.

``runtime_injection`` remains the stable public entry point.  Each module here
owns one native runtime protocol, while this package only shares the receipt
vocabulary, STOP/lock gates and HTTP mechanics that all transports must keep
identical.
"""
