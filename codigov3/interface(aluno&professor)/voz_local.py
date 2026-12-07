"""Síntese de fala da Léia com o modelo Dii instalado no servidor."""

import io
from pathlib import Path
from threading import Lock
import wave

MODELO_DII = Path(__file__).resolve().parent / "vozes" / "dii_pt-BR.onnx"
CONFIG_DII = MODELO_DII.with_suffix(".onnx.json")
_lock_voz = Lock()
_voz = None


class VozIndisponivel(RuntimeError):
    pass


def sintetizar(texto):
    """Gera um WAV em memória, sem serviços externos."""
    global _voz
    with _lock_voz:
        try:
            if _voz is None:
                from piper_tts import PiperVoice

                _voz = PiperVoice.load(MODELO_DII, config_path=CONFIG_DII)

            with io.BytesIO() as buffer:
                with wave.open(buffer, "wb") as audio:
                    _voz.synthesize_wav(texto, audio)
                dados = buffer.getvalue()
                if len(dados) <= 44:
                    raise ValueError("A síntese não retornou amostras de áudio.")
                return dados
        except Exception as erro:
            raise VozIndisponivel(str(erro)) from erro
