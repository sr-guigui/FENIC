"""Execute uma vez com internet no computador que roda o LeiaLab."""

from pathlib import Path
import shutil
import subprocess
import sys
from urllib.request import urlopen

from voz_local import CONFIG_DII, MODELO_DII, sintetizar, VozIndisponivel

PASTA = Path(__file__).resolve().parent
FONTE_MODELO = "https://huggingface.co/Phoonnx/pipertts_pt-BR_dii/resolve/9f1313d683527c93db8541f2f54d40c6ff5ad309/"
ARQUIVOS = {
    PASTA / "Sortable.min.js":
        "https://cdnjs.cloudflare.com/ajax/libs/Sortable/1.15.7/Sortable.min.js",
    PASTA / "html5-qrcode.min.js":
        "https://cdnjs.cloudflare.com/ajax/libs/html5-qrcode/2.3.8/html5-qrcode.min.js",
    CONFIG_DII: FONTE_MODELO + CONFIG_DII.name,
    MODELO_DII: FONTE_MODELO + MODELO_DII.name,
}


def baixar(destino, url):
    if destino.is_file() and destino.stat().st_size:
        return
    print(f"Baixando {destino.name}...", flush=True)
    destino.parent.mkdir(parents=True, exist_ok=True)
    parcial = destino.with_suffix(destino.suffix + ".part")
    try:
        with urlopen(url, timeout=90) as resposta, parcial.open("wb") as arquivo:
            shutil.copyfileobj(resposta, arquivo)
        tamanho_esperado = resposta.headers.get("Content-Length")
        tamanho_baixado = parcial.stat().st_size
        if not tamanho_baixado or (tamanho_esperado and tamanho_baixado != int(tamanho_esperado)):
            raise OSError(f"Download incompleto de {destino.name}.")
        parcial.replace(destino)
    finally:
        parcial.unlink(missing_ok=True)


def main():
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "piper-tts==1.9.0", "cryptography"],
        check=True,
    )
    for arquivo, url in ARQUIVOS.items():
        baixar(arquivo, url)

    teste = PASTA / "teste_voz_dii.wav"
    teste.write_bytes(sintetizar("Olá! Sou a Léia. Minha voz já funciona sem internet."))
    print(f"Preparação concluída. Para ouvir a voz, abra {teste.name}.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError, VozIndisponivel) as erro:
        sys.exit(f"Preparação incompleta: {erro}")
