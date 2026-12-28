"""One bounded-lifetime WinHTTP exchange for the private collection window."""
from contextlib import ExitStack
import ctypes
from ctypes import wintypes as win
import json
import sys


def exchange(port, target, expression):
    """One bounded CDP exchange over Windows' built-in WebSocket client, loopback only.

    Python's embedded runtime has no third-party browser or WebSocket packages.
    A single connection serves a single evaluation. Redirects and proxies are
    disabled. No browser address or script can be provided through HTTP.
    """
    dll = ctypes.WinDLL('winhttp', use_last_error=True)
    handle, number, text, ptr = win.HANDLE, win.DWORD, win.LPCWSTR, ctypes.c_void_p

    def native(name, result_type, *types):
        fn = getattr(dll, 'WinHttp' + name)
        fn.argtypes, fn.restype = types, result_type
        return fn

    def checked(value):
        if not value:
            raise ctypes.WinError(ctypes.get_last_error())
        return value

    close = native('CloseHandle', win.BOOL, handle)
    with ExitStack() as stack:
        def keep(value):
            stack.callback(close, checked(value))
            return value

        session = keep(native('Open', handle, text, number, text, text, number)('PAOE', 1, None, None, 0))
        checked(native('SetTimeouts', win.BOOL, handle, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)(
            session, 3000, 3000, 5000, 30000))
        connection = keep(native('Connect', handle, handle, text, win.WORD, number)(
            session, '127.0.0.1', port, 0))
        request = keep(native('OpenRequest', handle, handle, text, text, text, text, ptr, number)(
            connection, 'GET', target, None, None, None, 0))
        option = native('SetOption', win.BOOL, handle, number, ptr, number)
        never_redirect = number(0)
        checked(option(request, 88, ctypes.byref(never_redirect), ctypes.sizeof(never_redirect)))
        checked(option(request, 114, None, 0))  # WINHTTP_OPTION_UPGRADE_TO_WEB_SOCKET
        checked(native('SendRequest', win.BOOL, handle, text, number, ptr, number, number, ctypes.c_size_t)(
            request, None, 0, None, 0, 0, 0))
        checked(native('ReceiveResponse', win.BOOL, handle, ptr)(request, None))
        socket = keep(native('WebSocketCompleteUpgrade', handle, handle, ctypes.c_size_t)(request, 0))
        send = native('WebSocketSend', number, handle, number, ptr, number)
        receive = native('WebSocketReceive', number, handle, ptr, number, ptr, ptr)

        def command(operation):
            data = json.dumps(operation).encode()
            code = send(socket, 2, data, len(data))  # WINHTTP_WEB_SOCKET_UTF8_MESSAGE_BUFFER_TYPE
            if code:
                raise ctypes.WinError(code)
            chunk, size, kind = ctypes.create_string_buffer(65536), number(), number()
            output = bytearray()
            while True:
                code = receive(socket, chunk, len(chunk), ctypes.byref(size), ctypes.byref(kind))
                if code:
                    raise ctypes.WinError(code)
                if kind.value not in (2, 3):
                    raise ConnectionError('专用窗口已关闭')
                output.extend(chunk.raw[:size.value])
                if kind.value == 2:
                    message = json.loads(output)
                    if message.get('id') == operation['id']:
                        return message
                    output.clear()

        if expression is None:
            return command(dict(id=1, method='Browser.close'))
        # A sleeping Edge tab can answer a constant while timers, fetch and
        # FileReader callbacks stay frozen. Resume this dedicated page without
        # bringing its window to the foreground or repeating the user action.
        resumed = command(dict(id=0, method='Page.setWebLifecycleState', params=dict(state='active')))
        if 'error' in resumed:
            return dict(resume_failed=True)
        params = dict(expression=expression, awaitPromise=True, returnByValue=True, timeout=26000)
        return command(dict(id=1, method='Runtime.evaluate', params=params))


if __name__ == '__main__':
    # IPC only. Scripts and page data never appear in process arguments.
    port, target, expression = json.loads(sys.stdin.buffer.read())
    try:
        reply = exchange(port, target, expression)
    except (OSError, ValueError):
        sys.exit(2)
    sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode('utf-8'))
