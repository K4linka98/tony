"""Fotografa UMA janela pelo KWin (KDE), mesmo que ela esteja coberta por outras.

Uso (o window_bg.py chama assim, com o Python do SISTEMA):
    /usr/bin/python3 -I kwin_capture.py <id-da-janela> <arquivo-saida.raw>
Imprime um JSON com {"width", "height", "stride", "format"} e grava os pixels crus no arquivo.

COMO LER ESTE ARQUIVO (para aprender):
  O KWin (o "gerente de janelas" do KDE) guarda a imagem de cada janela, inclusive das que
  estão atrás de outras. Ele oferece isso pelo D-Bus (um "correio" entre programas do
  Linux): o serviço org.kde.KWin.ScreenShot2, função CaptureWindow.
  Nós mandamos a ponta de escrita de um "cano" (pipe) e o KWin escreve os pixels nele;
  uma thread lê a outra ponta ao mesmo tempo (se ninguém lesse, o cano encheria e
  os dois ficariam esperando um pelo outro para sempre — um "deadlock").
  Este arquivo NÃO importa nada do Tony de propósito: ele roda sozinho, no Python do
  sistema, que é quem tem o módulo "gi" (PyGObject) para falar com o D-Bus.
"""

import json
import os
import sys
import threading

DBUS_TIMEOUT_MS = 10000  # quanto esperamos a resposta do KWin (10 s).
READ_TIMEOUT_SECONDS = 10  # quanto esperamos a thread terminar de ler os pixels.


# Pede a imagem da janela ao KWin e devolve (informações, bytes dos pixels).
def capture(handle: str) -> tuple[dict, bytes]:
    import gi

    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    read_fd, write_fd = os.pipe()  # o "cano": o KWin escreve numa ponta, nós lemos na outra.
    chunks: list[bytes] = []

    def reader() -> None:
        with os.fdopen(read_fd, "rb") as pipe:
            chunks.append(pipe.read())  # lê até o KWin fechar a ponta dele.

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)  # o D-Bus da sessão do usuário.
    fds = Gio.UnixFDList.new()
    index = fds.append(write_fd)  # entrega a ponta de escrita junto com a mensagem.
    os.close(write_fd)  # a nossa cópia não é mais necessária (o KWin tem a dele).
    options = {  # sem moldura (barra de título) e sem o cursor do mouse; tamanho real.
        "include-decoration": GLib.Variant("b", False),
        "include-cursor": GLib.Variant("b", False),
        "native-resolution": GLib.Variant("b", True),
    }
    result, _ = bus.call_with_unix_fd_list_sync(
        "org.kde.KWin", "/org/kde/KWin/ScreenShot2", "org.kde.KWin.ScreenShot2", "CaptureWindow",
        GLib.Variant("(sa{sv}h)", (handle, options, index)), GLib.VariantType("(a{sv})"),
        Gio.DBusCallFlags.NONE, DBUS_TIMEOUT_MS, fds, None)
    # A lista "fds" guarda uma CÓPIA da ponta de escrita. Enquanto ela existir, o cano nunca
    # "fecha" e a leitura ficaria esperando para sempre: por isso apagamos antes de esperar.
    del fds
    thread.join(READ_TIMEOUT_SECONDS)
    meta = result.unpack()[0]
    return meta, (chunks[0] if chunks else b"")


# Modo programa: recebe os argumentos, grava os pixels e imprime as informações em JSON.
def main() -> int:
    if len(sys.argv) != 3:
        print(json.dumps({"error": "uso: kwin_capture.py <id> <saida.raw>"}))
        return 2
    try:
        meta, data = capture(sys.argv[1])
    except Exception as exc:  # noqa: BLE001 - qualquer falha vira JSON de erro para quem chamou.
        print(json.dumps({"error": str(exc)}))
        return 1
    with open(sys.argv[2], "wb") as out:
        out.write(data)
    keep = ("width", "height", "stride", "format")
    print(json.dumps({key: int(meta[key]) for key in keep if key in meta}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
