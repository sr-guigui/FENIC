"""Seleciona, via Groq, uma pergunta pedagógica sem publicar texto do modelo."""

import json
import os
from threading import BoundedSemaphore
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
MODELO_PADRAO = "llama-3.3-70b-versatile"
CONSULTAS = BoundedSemaphore(3)

# As perguntas só apontam o ponto a observar. Nenhum valor ou bloco novo vem da API.
PERGUNTAS = {
    "distancia": "Compare a distância percorrida com o objetivo do desafio.",
    "direcao": "Observe para onde o robô se move. A direção combina com o desafio?",
    "giro": "Observe como o robô vira. O que acontece com o caminho depois dessa curva?",
    "ordem": "Confira a ordem em que os blocos são executados. O momento de cada ação combina com o objetivo?",
    "repeticao": "Compare o que aconteceu a cada volta do laço com o que o desafio pede.",
    "sensor": "Compare o que o sensor procura com o que o desafio pede para observar.",
    "condicao": "Observe quando o robô toma a decisão. A condição representa a situação do desafio?",
    "ramos": "Compare o que acontece quando a condição é verdadeira e quando é falsa.",
    "tempo": "Veja quanto tempo o robô espera. Em que momento o desafio pede a próxima ação?",
    "estrutura": "Compare os blocos montados com o objetivo. Qual parte do comportamento ficou faltando?",
}

FOCOS_POR_BLOCO = {
    "andar": ("distancia", "direcao", "ordem"),
    "girar": ("giro", "direcao", "ordem"),
    "repetir": ("repeticao", "ordem"),
    "se": ("sensor", "condicao", "ramos", "ordem"),
    "dist": ("sensor", "condicao", "tempo", "ordem"),
    "cor": ("sensor", "tempo", "ordem"),
    "espera": ("tempo", "ordem"),
    "parar": ("ordem",),
}

DICAS_LOCAIS = {
    "5_01": "Compare a direção e a distância dos blocos de movimento com o enunciado.",
    "5_02": "Observe o ponto em que o robô terminou. Em que parte o caminho de volta se afasta do ponto inicial?",
    "5_03": "Compare os lados e as viradas. Em qual canto o trajeto começou a fugir do formato pedido?",
    "5_04": "Observe o que o robô procura e o que acontece depois. Essa ordem corresponde ao desafio?",
    "5_05": "Observe em quais situações o robô se move ou para. O que muda quando há algo à frente?",
    "8_01": "Observe a repetição e as curvas. Em qual trecho o trajeto começou a se afastar do ponto inicial?",
    "8_02": "Compare os movimentos dentro de uma repetição. O que acontece com a direção nas curvas sucessivas?",
    "8_03": "Observe a reação ao obstáculo e compare com a reação quando o caminho está livre.",
    "8_04": "Compare a decisão do robô quando encontra a cor com o que ele faz enquanto procura.",
    "8_05": "Confira onde o padrão do trajeto começa e se repete. A quantidade de blocos atende ao desafio?",
}


def pedir_foco(chave, desafio, programa, diagnostico):
    blocos = [
        {"bloco": i, "focos": FOCOS_POR_BLOCO[b["t"]]}
        for i, b in enumerate(programa, start=1)
    ]
    dados = {
        "enunciado": desafio["descricao"],
        "criterio": desafio["criterio"],
        "programa_esp32": programa,
        "diagnostico_privado": diagnostico,
        "blocos_principais": blocos,
    }
    instrucao = (
        "Você é a orientadora de programação da Léia. Compare o JSON executado "
        "com o enunciado e o critério, usando o diagnóstico como evidência. "
        "Identifique o primeiro ponto útil para o aluno observar. "
        'Responda só com um objeto JSON {"bloco": inteiro, "foco": texto}. '
        "Use o número e um foco permitido de um bloco principal relevante. "
        "Se o problema estiver em um bloco interno, aponte para seu bloco principal. "
        "Para um bloco ausente ou uma diferença global, use bloco 0 e escolha um de: "
        + ", ".join(PERGUNTAS)
        + ". O resultado será convertido em uma pergunta, sem revelar a solução."
    )
    corpo = {
        "model": os.getenv("GROQ_MODEL") or MODELO_PADRAO,
        "messages": [
            {"role": "system", "content": instrucao},
            {"role": "user", "content": json.dumps(dados, ensure_ascii=False)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0,
        "max_completion_tokens": 120,
    }
    req = Request(ENDPOINT, json.dumps(corpo).encode("utf-8"), {
        "Authorization": "Bearer " + chave,
        "Content-Type": "application/json",
    })
    with urlopen(req, timeout=6) as resposta:
        dados = json.load(resposta)
    return json.loads(dados["choices"][0]["message"]["content"])


def personalizar_dica(desafio, programa, diagnostico):
    local = DICAS_LOCAIS[desafio["id"]]
    chave = os.getenv("GROQ_API_KEY", "").strip()
    if not chave or not CONSULTAS.acquire(blocking=False):
        return local
    try:
        escolha = pedir_foco(chave, desafio, programa, diagnostico)
        if not isinstance(escolha, dict):
            return local
        bloco, foco = escolha.get("bloco"), escolha.get("foco")
        if type(bloco) is not int or not 0 <= bloco <= len(programa):
            return local
        if not isinstance(foco, str) or foco not in PERGUNTAS:
            return local
        if bloco and foco not in FOCOS_POR_BLOCO[programa[bloco - 1]["t"]]:
            return local
        pergunta = PERGUNTAS[foco]
        return "Repare no bloco %d da sequência principal. %s" % (bloco, pergunta) if bloco else pergunta
    except HTTPError as erro:
        print("[GROQ] HTTP %d; usando dica local." % erro.code)
    except (URLError, OSError, ValueError, KeyError, TypeError, IndexError):
        print("[GROQ] Serviço indisponível ou resposta inválida; usando dica local.")
    finally:
        CONSULTAS.release()
    return local
