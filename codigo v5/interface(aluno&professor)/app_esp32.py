# -*- coding: utf-8 -*-
# =====================================================================
#  LeiaLab - Servidor (aluno + professor + robô ESP32)        V5
# ---------------------------------------------------------------------
#  Rode com:  python app_esp32.py
#
#  Telas:   http://IP:5000/aluno       (alunos)
#           http://IP:5000/professor   (professor)
#           https://IP:5443/aluno      (alunos, versão segura -> libera a CÂMERA)
#  ESP32:   SERVIDOR_URL = "http://IP:5000"  (o robô sempre usa a porta 5000)
#
#  Arquivos na mesma pasta: leialab_aluno_arduino.html,
#  leialab_professor_arduino.html, Sortable.min.js, html5-qrcode.min.js
#
#  Os arquivos da interface são locais. As dicas personalizadas usam a Groq.
#  IP manual (se o detectado estiver errado):  python app_esp32.py 192.168.0.10
# =====================================================================
import json
import math
import os
import random
import socket
import ssl
import subprocess
import sys
import threading
import time
import uuid

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from feedback_groq import personalizar_dica

PASTA = os.path.dirname(os.path.abspath(__file__))
ARQUIVO_ALUNO = os.path.join(PASTA, "leialab_aluno_arduino.html")
ARQUIVO_PROFESSOR = os.path.join(PASTA, "leialab_professor_arduino.html")
PORTA_HTTP = 5000
PORTA_HTTPS = 5443

# ------------------------------------------------------------------ limites
EQUIPES = ("vermelho", "verde", "azul")
CORES_SENSOR = ("vermelho", "verde", "azul", "nenhuma")

MAX_CM_BLOCO = 100
MAX_CM_TOTAL = 400
AVISO_CM_TOTAL = 250
MAX_GRAUS_BLOCO = 360
MAX_VEZES_REPETIR = 20
MAX_TEMPO_SENSOR = 30
MAX_ESPERA = 60                 # bloco Intervalo (segundos)
# Tempos do robô (espelham o main.cpp; só servem para estimar a duração do programa)
PAUSA_ENTRE_BLOCOS = 2.0
CM_POR_SEGUNDO = 12.0
GRAUS_POR_SEGUNDO = 120.0
AVISO_TEMPO_TOTAL = 90
MIN_DIST_SENSOR = 2
MAX_DIST_SENSOR = 200
MAX_PROFUNDIDADE = 3
MAX_BLOCOS = 60
ROBO_ONLINE_SEG = 3.0

# ------------------------------------------------------------------ estado
lock = threading.RLock()

programas = {
    cor: {"id": 0, "squad": "Squad %s" % cor.capitalize(), "programa": [], "enviado_em": None, "tentativa": None}
    for cor in EQUIPES
}

robo = {
    "ultimo_contato": 0.0, "dist": None, "cor": "nenhuma", "r": 0, "g": 0, "b": 0,
    "estado": "ocioso", "equipe": None, "parar_ate": 0.0,
}

# aula atual (o professor escolhe; os alunos consultam)
aula = {"ativa": False, "professor": None, "turma": None, "atividade": None, "versao": 0}

# progresso por squad: tentativas e acertos do desafio atual
progresso = {cor: {"tent": 0, "ok": False, "ultima": None} for cor in EQUIPES}

feedbacks = []
_proximo_feedback = 1


execucoes = {}  # última execução de cada equipe, independente do próximo envio


def agora_hora():
    return time.strftime("%H:%M:%S")


def add_feedback(cor, texto, tipo="info", fase=None):
    global _proximo_feedback
    with lock:
        item = {"id": _proximo_feedback, "hora": agora_hora(), "cor": cor, "tipo": tipo, "texto": texto}
        item.update(fase=fase, criado=time.monotonic())
        _proximo_feedback += 1
        feedbacks.append(item)
        del feedbacks[:-150]
    return item


def fala(*opcoes):
    return random.choice(opcoes)


# ------------------------------------------------------------------ utilidades
def cor_do_squad(nome):
    nome = nome.lower() if isinstance(nome, str) else ""
    for cor in EQUIPES:
        if cor in nome:
            return cor
    return None


def squad_fala(cor):
    return u"squad %s" % cor


def numero(valor):
    if valor is None or valor == "":
        return None
    try:
        n = float(valor)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(n):
        return None
    return n


def inteiro_ou_decimal(n):
    return int(n) if float(n).is_integer() else round(n, 1)


class ErroPrograma(Exception):
    def __init__(self, mensagem, tipo="erro"):
        super(ErroPrograma, self).__init__(mensagem)
        self.mensagem = mensagem
        self.tipo = tipo


# ------------------------------------------------------------------ validação dos blocos
NOMES_BLOCOS = {
    "andar": u"Andar", "girar": u"Girar", "repetir": u"Repetir",
    "se_entao": u"Se / Senão", "ultrassonico": u"Ultrassônico", "cor": u"Cor",
    "intervalo": u"Intervalo", "parar": u"Parar",
}


def compilar_lista(acoes, sq, nivel, contador):
    if nivel > MAX_PROFUNDIDADE:
        raise ErroPrograma(fala(
            u"Ih, %s, blocos demais dentro de blocos e eu me perdi toda! Que tal simplificar um pouco?" % sq,
            u"Muita caixa dentro de caixa, %s! Eu me enrolo fácil. Tenta organizar com menos níveis, por favor." % sq,
        ))

    if acoes is not None and not isinstance(acoes, list):
        raise ErroPrograma(u"Confira a lista de blocos.")
    saida = []
    for ordem, no in enumerate(acoes or [], start=1):
        contador[0] += 1
        if contador[0] > MAX_BLOCOS:
            raise ErroPrograma(u"Nossa, %s, são blocos demais (%d é o meu limite)! Vamos encurtar?" % (sq, MAX_BLOCOS))

        if not isinstance(no, dict):
            raise ErroPrograma(u"Confira o formato do bloco %d." % ordem)
        tipo = no.get("tipo")
        p = no.get("parametros") or {}
        if not isinstance(tipo, str) or not isinstance(p, dict):
            raise ErroPrograma(u"Confira o formato do bloco %d." % ordem)
        nome = NOMES_BLOCOS.get(tipo, str(tipo))
        onde = (u"o bloco %d (%s)" % (ordem, nome)) if nivel == 0 else (u"um bloco %s lá dentro" % nome)
        faltou = ErroPrograma(u"Opa, %s, falta preencher %s. Confere os campos vermelhos!" % (sq, onde))

        if tipo == "andar":
            direcao = p.get("direcao")
            cm = numero(p.get("cm"))
            if direcao not in ("frente", "tras") or cm is None or cm <= 0:
                raise faltou
            if cm > MAX_CM_BLOCO:
                raise ErroPrograma(fala(
                    u"Nossa, %s, o caminho é bem longo! Sou meio desastrada em distâncias grandes. Que tal diminuir um pouquinho (até %d cm)?" % (sq, MAX_CM_BLOCO),
                    u"Uau, %s, %s cm de uma vez? Tenho medo de cair da mesa! Que tal reduzir pra até %d cm?" % (sq, inteiro_ou_decimal(cm), MAX_CM_BLOCO),
                ))
            saida.append({"t": "andar", "d": direcao, "cm": inteiro_ou_decimal(cm)})

        elif tipo == "girar":
            direcao = p.get("direcao")
            graus = numero(p.get("graus"))
            if direcao not in ("esquerda", "direita") or graus is None or graus <= 0:
                raise faltou
            if graus > MAX_GRAUS_BLOCO:
                raise ErroPrograma(u"Se eu girar %s° de uma vez fico tonta, %s! Sou bem molenga pra isso. Que tal no máximo %d°?" % (inteiro_ou_decimal(graus), sq, MAX_GRAUS_BLOCO))
            saida.append({"t": "girar", "d": direcao, "g": inteiro_ou_decimal(graus)})

        elif tipo == "repetir":
            vezes = numero(p.get("vezes"))
            if vezes is None or vezes < 1:
                raise faltou
            if vezes > MAX_VEZES_REPETIR:
                raise ErroPrograma(u"Repetir %d vezes é muita coisa, %s! Eu me canso rápido. Que tal no máximo %d?" % (int(vezes), sq, MAX_VEZES_REPETIR))
            filhos = compilar_lista(no.get("acoes_internas"), sq, nivel + 1, contador)
            if not filhos:
                raise ErroPrograma(u"O %s do bloco %d está vazio, %s! Arrasta alguns blocos pra dentro dele." % (nome, ordem, sq))
            saida.append({"t": "repetir", "n": int(vezes), "c": filhos})

        elif tipo == "se_entao":
            sensor = p.get("sensor")
            item = {"t": "se"}
            if sensor == "ultrassonico":
                operador = p.get("operador")
                dist = numero(p.get("distancia"))
                if operador not in ("menor", "maior") or dist is None:
                    raise faltou
                if not (MIN_DIST_SENSOR <= dist <= MAX_DIST_SENSOR):
                    raise ErroPrograma(u"Meus olhinhos só enxergam de %d a %d cm, %s! Ajusta a distância do %s." % (MIN_DIST_SENSOR, MAX_DIST_SENSOR, sq, nome))
                item.update({"s": "dist", "op": "<" if operador == "menor" else ">", "v": inteiro_ou_decimal(dist)})
            elif sensor == "cor":
                cor = p.get("cor")
                if cor not in CORES_SENSOR:
                    raise faltou
                item.update({"s": "cor", "v": cor})
            else:
                raise faltou
            item["c"] = compilar_lista(no.get("acoes_se"), sq, nivel + 1, contador)
            item["e"] = compilar_lista(no.get("acoes_senao"), sq, nivel + 1, contador)
            if not item["c"] and not item["e"]:
                raise ErroPrograma(u"O %s do bloco %d está vazio, %s! Coloca o que eu devo fazer em cada caso." % (nome, ordem, sq))
            saida.append(item)

        elif tipo == "ultrassonico":
            operador = p.get("operador")
            dist = numero(p.get("distancia"))
            tempo = numero(p.get("tempo"))
            if operador not in ("menor", "maior") or dist is None or tempo is None or tempo <= 0:
                raise faltou
            if not (MIN_DIST_SENSOR <= dist <= MAX_DIST_SENSOR):
                raise ErroPrograma(u"Meus olhinhos só enxergam de %d a %d cm, %s! Ajusta a distância do bloco %d." % (MIN_DIST_SENSOR, MAX_DIST_SENSOR, sq, ordem))
            if tempo > MAX_TEMPO_SENSOR:
                raise ErroPrograma(u"Esperar %s segundos é muito tempo, %s! Eu perco a paciência. Tenta até %d s." % (inteiro_ou_decimal(tempo), sq, MAX_TEMPO_SENSOR))
            saida.append({"t": "dist", "op": "<" if operador == "menor" else ">",
                          "v": inteiro_ou_decimal(dist), "seg": inteiro_ou_decimal(tempo)})

        elif tipo == "cor":
            cor = p.get("cor")
            tempo = numero(p.get("tempo"))
            if cor not in CORES_SENSOR or tempo is None or tempo <= 0:
                raise faltou
            if tempo > MAX_TEMPO_SENSOR:
                raise ErroPrograma(u"Esperar %s segundos é muito tempo, %s! Eu perco a paciência. Tenta até %d s." % (inteiro_ou_decimal(tempo), sq, MAX_TEMPO_SENSOR))
            saida.append({"t": "cor", "v": cor, "seg": inteiro_ou_decimal(tempo)})

        elif tipo == "intervalo":
            tempo = numero(p.get("tempo"))
            if tempo is None or tempo <= 0:
                raise faltou
            if tempo > MAX_ESPERA:
                raise ErroPrograma(fala(
                    u"Esperar %s segundos é uma eternidade, %s! Eu pego no sono parada. Que tal até %d s?" % (inteiro_ou_decimal(tempo), sq, MAX_ESPERA),
                    u"Nossa, %s, %s segundos de pausa? Eu desligo de tédio! Tenta no máximo %d s." % (sq, inteiro_ou_decimal(tempo), MAX_ESPERA)))
            saida.append({"t": "espera", "seg": inteiro_ou_decimal(tempo)})

        elif tipo == "parar":
            saida.append({"t": "parar"})

        else:
            raise ErroPrograma(u"Não conheço o bloco '%s', %s. Tenta de novo com os blocos da lista!" % (tipo, sq))

    return saida


def distancia_total(programa):
    total = 0.0
    for b in programa:
        t = b["t"]
        if t == "andar":
            total += b["cm"]
        elif t == "repetir":
            total += b["n"] * distancia_total(b["c"])
        elif t == "se":
            total += max(distancia_total(b["c"]), distancia_total(b["e"]))
    return total


def usa_sensor(programa):
    for b in programa:
        if b["t"] in ("se", "dist", "cor"):
            return True
        if b["t"] == "repetir" and usa_sensor(b["c"]):
            return True
    return False


# ------------------------------------------------------------------ ferramentas de análise
def simular(programa):
    """Simula o trajeto no plano (0,0 olhando para +y). Esquerda = giro positivo.
    'se' não pode ser previsto: só marca tem_se."""
    st = {"x": 0.0, "y": 0.0, "ang": 0.0, "frente": 0.0, "tras": 0.0,
          "giros": [], "andares": [], "movimentos": [], "tem_se": False, "parou": False}
    cont = [0]

    def run(lista):
        """Devolve True quando o programa foi encerrado (bloco Parar ou limite de segurança)."""
        for b in lista:
            if cont[0] > 6000:
                return True
            t = b["t"]
            if t == "andar":
                cont[0] += 1
                sinal = 1 if b["d"] == "frente" else -1
                r = math.radians(st["ang"])
                st["x"] += -math.sin(r) * b["cm"] * sinal
                st["y"] += math.cos(r) * b["cm"] * sinal
                st["frente" if sinal > 0 else "tras"] += b["cm"]
                st["andares"].append((b["d"], b["cm"]))
                st["movimentos"].append("andar")
            elif t == "girar":
                cont[0] += 1
                g = b["g"] if b["d"] == "esquerda" else -b["g"]
                st["ang"] += g
                st["giros"].append(g)
                st["movimentos"].append("girar")
            elif t == "repetir":
                for _ in range(b["n"]):
                    if run(b["c"]):
                        return True
            elif t == "se":
                st["tem_se"] = True
            elif t == "parar":
                st["parou"] = True
                return True
        return False
    run(programa)
    st["dist_origem"] = math.hypot(st["x"], st["y"])
    a = st["ang"] % 360.0
    st["ang_final"] = min(a, 360.0 - a)       # 0 = olhando para onde começou
    return st


def percorrer(programa):
    """Todos os blocos (inclusive os de dentro de repetir / se / senão)."""
    for b in programa:
        yield b
        if b["t"] == "repetir":
            for x in percorrer(b["c"]):
                yield x
        elif b["t"] == "se":
            for x in percorrer(b["c"]):
                yield x
            for x in percorrer(b["e"]):
                yield x


def contar_blocos(programa):
    return len(list(percorrer(programa)))


def tem_bloco(programa, tipo):
    return any(b["t"] == tipo for b in percorrer(programa))


def achar_repeticao(lista):
    """Procura blocos iguais em sequência que um 'Repetir' resolveria.
    Devolve (tamanho_do_padrao, vezes) ou None."""
    n = len(lista)
    melhor = None
    for p in range(1, 5):
        minimo = 3 if p == 1 else 2
        for i in range(0, n - p * minimo + 1):
            padrao = lista[i:i + p]
            k = 1
            while i + (k + 1) * p <= n and lista[i + k * p:i + (k + 1) * p] == padrao:
                k += 1
            if k >= minimo and (melhor is None or p * k > melhor[0] * melhor[1]):
                melhor = (p, k)
    return melhor


def graus_txt(g):
    return u"%s°" % inteiro_ou_decimal(abs(g))


def listas_do_programa(programa):
    """Cada sequência de blocos: a principal e as de dentro de Repetir / Se / Senão."""
    yield programa
    for b in programa:
        if b["t"] == "repetir":
            for l in listas_do_programa(b["c"]):
                yield l
        elif b["t"] == "se":
            for chave in ("c", "e"):
                for l in listas_do_programa(b[chave]):
                    yield l


def tempo_estimado(programa):
    """Duração aproximada em segundos, já contando a pausa entre blocos (pior caso)."""
    t = 0.0
    for b in programa:
        k = b["t"]
        if k == "andar":
            t += PAUSA_ENTRE_BLOCOS + b["cm"] / CM_POR_SEGUNDO
        elif k == "girar":
            t += PAUSA_ENTRE_BLOCOS + b["g"] / GRAUS_POR_SEGUNDO
        elif k in ("espera", "dist", "cor"):
            t += PAUSA_ENTRE_BLOCOS + b["seg"]
        elif k == "repetir":
            t += b["n"] * tempo_estimado(b["c"])
        elif k == "se":
            t += PAUSA_ENTRE_BLOCOS + max(tempo_estimado(b["c"]), tempo_estimado(b["e"]))
        elif k == "parar":
            break
    return t


def avisos_gerais(programa, sq):
    """Dicas que valem para qualquer atividade (desafio ou modo livre)."""
    msgs = []
    avisou_parar = avisou_espera = False
    for lista in listas_do_programa(programa):
        for i, b in enumerate(lista):
            if b["t"] == "parar" and i < len(lista) - 1 and not avisou_parar:
                avisou_parar = True
                msgs.append((u"aviso", fala(
                    u"Hmm, %s, depois do bloco Parar eu desligo e esqueço tudo! Os blocos que vêm depois dele nunca vão acontecer." % sq,
                    u"Ih, %s, o Parar me deixa paradinha de vez, e os blocos seguintes ficam sem uso. Será que ele deveria ficar no fim, ou dentro de um Se?" % sq)))
            if b["t"] == "espera" and i + 1 < len(lista) and lista[i + 1]["t"] == "espera" and not avisou_espera:
                avisou_espera = True
                msgs.append((u"dica", u"Dois Intervalos seguidos, %s? Eu me confundo com tanta espera! Que tal somar os tempos num bloco só?" % sq))
    if programa and programa[-1]["t"] == "parar":
        if len(programa) == 1:
            msgs.append((u"dica", u"Só com o Parar eu fico paradinha, %s! Que tal colocar alguns blocos de movimento antes dele?" % sq))
        elif not any(b["t"] == "se" for b in percorrer(programa)):
            msgs.append((u"dica", u"O Parar no final é opcional, %s: eu paro sozinha quando termino. Ele brilha mesmo dentro de um Se / Senão, pra eu parar só quando algo acontecer!" % sq))
    if not usa_sensor(programa) and tempo_estimado(programa) > AVISO_TEMPO_TOTAL:
        msgs.append((u"aviso", u"Com a pausa de %d s entre os blocos, vou demorar uns %d segundos, %s! Eu canso fácil. Dá pra encurtar?" % (
            PAUSA_ENTRE_BLOCOS, int(tempo_estimado(programa)), sq)))
    return msgs


# ------------------------------------------------------------------ desafios (feedbacks de efeito pratfall)
# Pratfall: a Léia admite os próprios tropeços (é meio desastrada, se atrapalha, tem medo de
# cair da mesa) e, com esse jeito amigável, empurra o aluno para o acerto sem entregar a resposta.
# Cada função recebe (programa_compacto, simulacao, "squad azul") e devolve (acertou, [(tipo, texto)]).

def _sem_andar(sq):
    return (u"aviso", fala(
        u"Hmm, %s, eu ainda não saí do lugar! Sou meio preguiçosa sem um bloco de Andar. Será que falta algum?" % sq,
        u"Fiquei parada igual estátua, %s! Acho que esqueci como se anda... será que falta um bloco de Andar?" % sq))


def av_5_01(p, s, sq):
    if not s["andares"]:
        return False, [_sem_andar(sq)]
    liq = s["frente"] - s["tras"]
    if liq < 0:
        return False, [(u"aviso", u"Ih, %s, estou indo de ré! Sou desastrada de costas e o desafio pede pra FRENTE. Que tal trocar a direção?" % sq)]
    if s["tras"] or s["giros"] or s["tem_se"]:
        return False, [("dica", "O desafio pede um deslocamento direto para a frente.")]
    if abs(liq - 30) <= 2:
        return True, [(u"ok", fala(
            u"Isso, %s! Os 30 cm saíram certinhos. Até eu me surpreendi, e olha que me atrapalho com régua!" % sq,
            u"Acertou em cheio, %s! 30 cm exatos. Eu sozinha teria passado do ponto, hehe." % sq))]
    if liq < 30:
        return False, [(u"dica", fala(
            u"Quase, %s! Pela minha conta só ando uns %s cm, e eu fico curta fácil. Será que dá pra aumentar um pouquinho?" % (sq, inteiro_ou_decimal(liq)),
            u"Hmm, %s, acho que não chego lá: são só %s cm. Que tal esticar um pouco o caminho?" % (sq, inteiro_ou_decimal(liq))))]
    return False, [(u"dica", fala(
        u"Opa, %s, eu passaria do ponto com esses %s cm! Me empolgo fácil. Que tal diminuir um pouquinho?" % (sq, inteiro_ou_decimal(liq)),
        u"Nossa, %s, o caminho ficou mais longo do que o pedido (%s cm). Será que dá pra encurtar?" % (sq, inteiro_ou_decimal(liq))))]


def av_5_02(p, s, sq):
    if not s["andares"]:
        return False, [_sem_andar(sq)]
    if s["frente"] + s["tras"] < 10:
        return False, [(u"dica", u"%s, eu andei tão pouquinho que nem dá pra saber se voltei! Que tal um caminho de ida mais comprido?" % sq.capitalize())]
    if s["dist_origem"] <= 3:
        usou_giro = bool(s["giros"])
        extra = u"Dá pra voltar girando ou de ré, e você achou um jeito!" if usou_giro != (s["tras"] > 0) else u"Boa combinação!"
        return True, [(u"ok", u"Voltei pro ponto de partida, %s! %s Eu teria me perdido no meio do caminho, hehe." % (sq, extra))]
    if not s["giros"] and s["tras"] == 0:
        return False, [(u"dica", u"Eu fui, fui, fui... e agora, %s? Só sei andar pra frente e me perco fácil. Como será que eu volto?" % sq)]
    if s["ang_final"] > 20 and s["tras"] == 0:
        return False, [(u"dica", u"Girei %s no total, %s, mas ainda estou meio torta. Pra eu voltar de frente pro começo, de quantos graus é a meia-volta?" % (graus_txt(s["ang"]), sq))]
    d = int(round(s["dist_origem"]))
    return False, [(u"dica", fala(
        u"Estou a %d cm do ponto de partida, %s! Será que a ida e a volta têm o mesmo tamanho?" % (d, sq),
        u"Quase lá, %s! Só que parei a uns %d cm do começo. Confere as distâncias da ida e da volta?" % (sq, d)))]


def _lados_iguais(s):
    cms = [c for d, c in s["andares"]]
    return len(cms) > 0 and max(cms) - min(cms) <= 1


def _quadrado(s):
    if len(s["andares"]) != 4 or any(d != "frente" for d, c in s["andares"]) or not _lados_iguais(s):
        return False
    if s["movimentos"] != ["andar", "girar"] * 4 or s["tem_se"]:
        return False
    primeiro_giro = s["giros"][0]
    if any(abs(abs(g) - 90) > 1 or g * primeiro_giro <= 0 for g in s["giros"]):
        return False
    return s["dist_origem"] <= 3 and s["ang_final"] <= 3


def av_5_03(p, s, sq):
    if not s["andares"]:
        return False, [_sem_andar(sq)]
    if any(d != "frente" for d, c in s["andares"]):
        return False, [(u"aviso", u"Ih, %s, eu andei de ré em algum lado! Sou toda desastrada de costas. No quadrado perfeito use Andar para a FRENTE." % sq)]
    if not s["giros"]:
        return False, [(u"dica", u"Só andei em linha reta, %s! Pra fazer os cantos do quadrado eu preciso girar para a DIREITA. Falta algum bloco de Girar?" % sq)]
    if any(g > 0 for g in s["giros"]):
        if any(g < 0 for g in s["giros"]):
            return False, [(u"dica", u"Girei pra esquerda e também pra direita, %s, e acabei toda tonta! Para o quadrado fechar certinho, use o bloco Girar apenas para a DIREITA." % sq)]
        return False, [(u"dica", fala(
            u"Opa, %s, eu virei para a ESQUERDA e me perdi na direção! Esse desafio pede para fazer o quadrado girando para a DIREITA. Troca o lado nos blocos de Girar?" % sq,
            u"Quase lá, %s! Só que eu virei para a ESQUERDA e acabei indo pro lado errado. Releia o desafio: os giros precisam ser para a DIREITA!" % sq))]
    if len(s["andares"]) != 4 and not tem_bloco(p, "repetir"):
        return False, [(u"dica", u"Contei %d lado(s) no meu caminho, %s. Um quadrado tem quantos lados? Eu me confundo com a conta, ajuda aí!" % (len(s["andares"]), sq))]
    if not _lados_iguais(s):
        return False, [(u"dica", u"Meus lados ficaram de tamanhos diferentes, %s, e eu fico toda torta! Num quadrado todos os lados são iguais, será?" % sq)]
    menor_lado = min(c for d, c in s["andares"])
    if menor_lado < 10:
        return False, [(u"dica", u"Esses ladinhos ficaram muito curtos (%s cm), %s! Assim eu nem consigo desenhar o quadrado direito. Faça cada lado com pelo menos 10 cm." % (inteiro_ou_decimal(menor_lado), sq))]
    angs = set(int(round(abs(g))) for g in s["giros"])
    if len(angs) == 1 and 90 not in angs:
        a = list(angs)[0]
        return False, [(u"dica", u"Fiz uma curva de %d° para a direita e me atrapalhei toda, %s! Os cantos de um quadrado são retos: quantos graus tem um canto reto?" % (a, sq))]
    if len(angs) > 1:
        return False, [(u"dica", u"Meus giros ficaram diferentes uns dos outros, %s, e fico tonta. Num quadrado todos os cantos são iguais (90° para a direita)!" % sq)]
    if _quadrado(s) and all(g < 0 for g in s["giros"]):
        if not tem_bloco(p, "repetir"):
            return True, [(u"ok", u"Muito bom, %s! O código ficou ótimo e o quadrado perfeito girando para a direita fechou certinho." % sq),
                          (u"dica", fala(
                              u"Reparei que você repetiu os mesmos blocos 4 vezes. Que tal tentarmos agora com o bloco de Repetir? Você escreve menos e eu faço igualzinho!",
                              u"Agora um desafio pra você, %s: dá pra fazer esse mesmo quadrado com o bloco de Repetir? Eu me embolo com tanto bloco, hehe." % sq))]
        return True, [(u"ok", u"Uau, %s, quadrado perfeito girando para a direita e ainda com o Repetir! Seu código ficou curtinho, eu nem me atrapalhei. Topa o próximo desafio?" % sq)]
    return False, [(u"dica", fala(
        u"Estou quase fechando o quadrado, %s! Mas não voltei exatamente pro começo. Tem algum lado ou giro de 90° à direita faltando?" % sq,
        u"Humm, %s, meu quadrado ficou aberto, como se eu tropeçasse no último canto. Será que falta um giro para a direita ou um lado?" % sq))]


def av_5_04(p, s, sq):
    blocos = list(percorrer(p))
    cores = [b for b in blocos if b["t"] == "cor"]
    if not cores:
        return False, [(u"dica", u"Eu ainda não estou usando meus olhinhos, %s! Falta o bloco Sensor de Cor pra eu procurar a cor." % sq)]
    verdes = [b for b in cores if b["v"] == "verde"]
    if not verdes:
        c = cores[0]["v"]
        nome = u"nenhuma cor" if c == "nenhuma" else u"a cor %s" % c
        return False, [(u"dica", fala(
            u"Ainda não achei a cor que o desafio pede, %s! Estou procurando %s. Será que se tentarmos outra funciona?" % (sq, nome),
            u"Hmm, %s, ando procurando %s e acho que me confundi. Releia o desafio: qual era a cor mesmo?" % (sq, nome)))]
    if verdes[0]["seg"] > 10:
        return False, [("dica", "O tempo máximo de espera pela cor excede o enunciado.")]
    if verdes[0]["seg"] < 3:
        return False, [(u"dica", u"Só vou olhar por %s segundinho(s), %s, e meus olhos são lentos! Me dá mais tempo pra procurar o verde?" % (inteiro_ou_decimal(verdes[0]["seg"]), sq))]
    ordem = [b for b in blocos if b["t"] in ("cor", "andar")]
    idx_cor = next(i for i, b in enumerate(ordem) if b["t"] == "cor" and b["v"] == "verde")
    if any(b["t"] == "andar" for b in ordem[:idx_cor]):
        return False, [("dica", "Há movimento antes de procurar a cor.")]
    depois = [b for b in ordem[idx_cor + 1:] if b["t"] == "andar" and b["d"] == "frente"]
    if not depois:
        return False, [(u"dica", u"Achei o verde, %s, e agora? Fiquei sem saber o que fazer! Depois de achar a cor eu preciso andar pra frente." % sq)]
    cm = depois[0]["cm"]
    if cm < 17:
        return False, [(u"dica", u"Quase, %s! Depois do verde eu ando só %s cm e fico curta. Releia quanto o desafio pede." % (sq, inteiro_ou_decimal(cm)))]
    if cm > 23:
        return False, [(u"dica", u"Passei do ponto depois do verde, %s (%s cm)! Me empolgo fácil. Releia quanto o desafio pede." % (sq, inteiro_ou_decimal(cm)))]
    return True, [(u"ok", u"Mandou bem, %s! Achei o verde e andei os 20 cm. Meus olhinhos até que não são tão atrapalhados assim!" % sq)]


def av_5_05(p, s, sq):
    blocos = list(percorrer(p))
    andares = [b for b in blocos if b["t"] == "andar"]
    if not andares:
        return False, [_sem_andar(sq)]
    if not any(b["d"] == "frente" for b in andares):
        return False, [(u"aviso", u"Ih, %s, eu estou andando de ré! Meus olhinhos ultrassônicos ficam na FRENTE, então de costas eu não enxergo nada. Troca a direção do Andar para frente?" % sq)]

    ses_dist = [b for b in blocos if b["t"] == "se" and b.get("s") == "dist"]
    esperas_dist = [b for b in blocos if b["t"] == "dist"]
    if not ses_dist:
        if esperas_dist:
            return False, [(u"dica", u"Quase, %s! O bloco Ultrassônico sozinho me faz ficar parada esperando antes de andar. Para eu ir andando para a frente e vigiando ao mesmo tempo, use o bloco Se / Senão com o sensor Ultrassônico!" % sq)]
        if any(b["t"] == "se" and b.get("s") == "cor" for b in blocos):
            return False, [(u"dica", u"Opa, %s, eu estou olhando as cores no chão em vez de olhar pra frente! No bloco Se / Senão, troque o sensor para Ultrassônico." % sq)]
        return False, [(u"dica", u"Eu estou andando de olhos fechados, %s, e vou acabar batendo! Coloque um bloco Se / Senão com o sensor Ultrassônico para eu detectar objetos na frente." % sq)]

    b = ses_dist[0]
    if b["op"] != "<":
        return False, [(u"dica", u"Estou parando quando o caminho está LIVRE (maior que %s cm), %s! Para detectar um objeto perto, a distância precisa ser MENOR que o valor escolhido." % (inteiro_ou_decimal(b["v"]), sq))]
    if b["v"] < 10:
        return False, [(u"dica", u"Só %s cm é perto demais, %s! Sou meio desastrada no freio e posso encostar no objeto. Tente um valor entre 10 e 40 cm (como 20 cm)." % (inteiro_ou_decimal(b["v"]), sq))]
    if b["v"] > 40:
        return False, [(u"dica", u"%s cm é longe demais, %s, vou frear assustada bem longe do objeto! Tente um valor mais perto, entre 10 e 40 cm (como 20 cm)." % (inteiro_ou_decimal(b["v"]), sq))]

    if not tem_bloco(p, "parar"):
        return False, [(u"dica", u"Eu até detecto o objeto, %s, mas esqueci como frear! Falta o bloco Parar para eu desligar os motores quando encontrar o obstáculo." % sq)]

    parou_no_se = any(x["t"] == "parar" for x in percorrer(b["c"]))
    parou_no_senao = any(x["t"] == "parar" for x in percorrer(b["e"]))
    if parou_no_senao and not parou_no_se:
        return False, [(u"dica", u"Ih, %s, coloquei o Parar no 'Senão', então eu paro justamente quando NÃO tem nada na frente! Coloque o bloco Parar dentro do 'Faça' (quando detectar o objeto)." % sq)]
    if not parou_no_se:
        return False, [(u"dica", u"Quase lá, %s! Para eu frear exatamente na hora em que detectar o objeto, coloque o bloco Parar dentro do 'Faça' do Se / Senão." % sq)]

    anda_no_se = any(x["t"] == "andar" and x["d"] == "frente" for x in percorrer(b["c"]))
    anda_no_senao = any(x["t"] == "andar" and x["d"] == "frente" for x in percorrer(b["e"]))
    if anda_no_se and not anda_no_senao:
        return False, [(u"dica", u"Opa, %s, coloquei o Andar dentro do 'Faça', então só ando quando já tem um objeto na frente! Coloque o Andar no 'Senão' (ou antes do Se / Senão) para eu andar enquanto o caminho estiver livre." % sq)]

    return True, [(u"ok", fala(
        u"Freio automático funcionando, %s! Vou andar para a frente e parar na hora se detectar um objeto a menos de %s cm. Zero batidas!" % (sq, inteiro_ou_decimal(b["v"])),
        u"Mandou bem, %s! Agora eu ando para a frente de olhos abertos e paro assim que o ultrassônico detectar um objeto!" % sq))]


def av_8_01(p, s, sq):
    if not s["andares"]:
        return False, [_sem_andar(sq)]
    if not tem_bloco(p, "repetir"):
        return False, [(u"dica", u"Cada lado do triângulo é igual, %s, e eu me canso de tanto bloco igual! Que tal usar o bloco Repetir?" % sq)]
    n = len(s["andares"])
    if n != 3:
        return False, [(u"dica", u"Contei %d lado(s) no meu caminho, %s. Quantos lados tem um triângulo? Eu me enrolo com a conta, ajuda aí!" % (n, sq))]
    if not _lados_iguais(s):
        return False, [(u"dica", u"Meus lados ficaram diferentes, %s! No triângulo equilátero todos medem igual." % sq)]
    if not s["giros"]:
        return False, [(u"dica", u"Só andei reto, %s! Pra virar a quina do triângulo eu preciso girar." % sq)]
    if s["tem_se"] or s["movimentos"] != ["andar", "girar"] * 3:
        return False, [("dica", "A sequência de movimentos não alterna lado e curva em cada repetição.")]
    if any(d != "frente" or not 15 <= cm <= 30 for d, cm in s["andares"]):
        return False, [("dica", "Direção ou comprimento de um lado fora do enunciado.")]
    g = s["giros"][0]
    if (all(abs(curva - g) <= 1 and abs(abs(curva) - 120) <= 1 for curva in s["giros"])
            and abs(abs(s["ang"]) - 360) <= 3 and s["dist_origem"] <= 3):
        return True, [(u"ok", u"Triângulo fechado, %s! Giros de 120° com Repetir, código elegante. Quase não tropecei nos cantos!" % sq)]
    if abs(abs(g) - 60) <= 1:
        return False, [(u"dica", u"Hehe, caí nessa também, %s! 60° é o ângulo de DENTRO do canto, mas eu giro por FORA. Quanto falta pra fechar uma volta de 360° em 3 curvas?" % sq)]
    total = int(round(abs(s["ang"])))
    return False, [(u"dica", fala(
        u"Dei %d° de giro no total, %s, e fico perdida! Pra fechar o triângulo eu preciso completar uma volta inteira (360°). Quanto vale cada curva?" % (total, sq),
        u"Com giros de %s eu não fecho o triângulo, %s! Será que a conta das 3 curvas dá uma volta inteira?" % (graus_txt(g), sq)))]


def av_8_02(p, s, sq):
    reps = [b for b in percorrer(p) if b["t"] == "repetir"]
    if not reps:
        return False, [(u"dica", u"Zigue-zague é sempre o mesmo movimento, %s, e eu me atrapalho com tanto bloco! Que tal usar o Repetir?" % sq)]
    for r in reps:
        dentro = [b for b in r["c"] if b["t"] != "espera"]
        if [b["t"] for b in dentro] != ["andar", "girar", "andar", "girar"]:
            continue
        ida, primeiro, volta, segundo = dentro
        if ida["d"] != "frente" or volta["d"] != "frente" or primeiro["d"] == segundo["d"]:
            continue
        if abs(primeiro["g"] - segundo["g"]) > 1 or r["n"] < 3:
            return False, [("dica", "Confira o equilíbrio dos dois giros e a quantidade de repetições.")]
        return True, []
    return False, [(u"dica", fala(
        u"Pro zigue-zague eu preciso virar pra um lado e depois pro outro, %s. Dentro do Repetir tem andar, girar à esquerda, andar e girar à direita?" % sq,
        u"Ainda não tô zigue-zagueando, %s! Falta girar pros dois lados dentro do Repetir. Me ajuda?" % sq))]


def av_8_03(p, s, sq):
    reps = [b for b in percorrer(p) if b["t"] == "repetir"]
    ses = [b for b in percorrer(p) if b["t"] == "se" and b.get("s") == "dist"]
    if not ses:
        return False, [(u"dica", u"Pra desviar eu preciso decidir, %s, e sou péssima em decidir sozinha! Falta o bloco Se / Senão com o ultrassônico." % sq)]
    if not reps:
        return False, [(u"dica", u"Um Se / Senão só olha uma vez, %s, e eu sou distraída! Que tal colocar dentro de um Repetir pra eu ficar vigiando?" % sq)]
    dentro_do_laco = [b for r in reps for b in percorrer(r["c"])
                      if b["t"] == "se" and b.get("s") == "dist"]
    if not dentro_do_laco:
        return False, [("dica", "A condição de distância está fora do laço.")]
    b = dentro_do_laco[0]
    if b["op"] != "<":
        return False, [(u"dica", u"Estou virando quando o caminho está LIVRE, %s! Acho que o certo é virar quando tem algo perto. Troca o 'Maior'?" % sq)]
    if b["v"] < 10 or b["v"] > 40:
        return False, [(u"dica", u"Com %s cm eu viro %s, %s! Tenta um valor entre 10 e 40 cm pra eu ter tempo de desviar." % (inteiro_ou_decimal(b["v"]), u"tarde demais" if b["v"] < 10 else u"cedo demais", sq))]
    gira = any(x["t"] == "girar" for x in percorrer(b["c"]))
    anda = [x for x in percorrer(b["e"]) if x["t"] == "andar" and x["d"] == "frente"]
    if not gira:
        return False, [(u"dica", u"Vi o obstáculo e travei, %s! Quando tem algo perto (no 'Faça'), o que eu preciso fazer pra desviar?" % sq)]
    if not anda:
        return False, [(u"dica", u"Quando o caminho está livre eu fico parada, %s! No 'Senão' me coloque pra andar." % sq)]
    if max(x["cm"] for x in anda) > 30:
        return False, [(u"dica", u"Meus passos estão longos demais, %s, e se aparecer um obstáculo no meio eu tropeço! Passos curtinhos me deixam reagir a tempo." % sq)]
    return True, [(u"ok", u"Radar funcionando, %s! Vigiei, desviei e não trombei em nada. Hoje eu até me senti esperta!" % sq),
                  (u"dica", u"Dica pro futuro: que tal colocar um sensor de cor aí dentro também? Dá pra fazer coisas bem legais.")]


def av_8_04(p, s, sq):
    ses = [b for b in percorrer(p) if b["t"] == "se" and b.get("s") == "cor"]
    reps = [b for b in percorrer(p) if b["t"] == "repetir"]
    if not ses:
        return False, [(u"dica", u"Pra procurar a cor eu preciso olhar e decidir, %s! Falta o bloco Se / Senão com o Sensor de Cor." % sq)]
    dentro_do_laco = [b for r in reps if r["n"] >= 3 for b in percorrer(r["c"])
                      if b["t"] == "se" and b.get("s") == "cor"]
    if not dentro_do_laco:
        return False, [("dica", "A decisão sobre a cor não está em um laço com a frequência pedida.")]
    b = dentro_do_laco[0]
    if b["v"] != "vermelho":
        return False, [("dica", "A cor usada na decisão é diferente da cor pedida.")]
    anda = [x for x in percorrer(b["e"]) if x["t"] == "andar" and x["d"] == "frente"]
    if not anda:
        return False, [(u"dica", u"Enquanto não vejo a cor eu fico parada, %s! No 'Senão', me coloque pra andar um pouquinho." % sq)]
    voltou = [x for x in percorrer(b["c"]) if x["t"] == "girar" and 170 <= x["g"] <= 190]
    if not voltou:
        return False, [(u"dica", u"Achei a cor e fiquei sem saber o que fazer, %s! Pra voltar pro lugar de onde saí, qual é a meia-volta?" % sq)]
    return True, [(u"ok", u"Caça à cor concluída, %s! Andei, achei o vermelho e dei meia-volta sem me embolar. Que equipe boa!" % sq)]


def av_8_05(p, s, sq):
    if not s["andares"]:
        return False, [_sem_andar(sq)]
    total = contar_blocos(p)
    if _quadrado(s):
        if total <= 3 and tem_bloco(p, "repetir"):
            return True, [(u"ok", u"Quadrado com só %d blocos, %s! Programa enxuto que até eu consigo decorar." % (total, sq))]
        if not tem_bloco(p, "repetir"):
            return False, [(u"dica", u"O quadrado fechou, %s, mas o desafio pede economia (no máximo 3 blocos)! Que tal o bloco Repetir?" % sq)]
        return False, [(u"dica", u"Quadrado certinho com Repetir, %s, mas usou %d blocos. Dá pra fazer com 3: o Repetir e dois blocos dentro dele!" % (sq, total))]
    return False, [(u"dica", fala(
        u"Meu quadrado ainda não fechou, %s! Lembra: quatro lados iguais e quatro cantos de 90°, tudo dentro de um Repetir." % sq,
        u"Ainda estou meio torta, %s! Pensa nos 4 lados e nos 4 cantos que se repetem: o que fica dentro do Repetir?" % sq))]


DESAFIOS = [
    {"id": "5_01", "turma": u"5º ano", "titulo": u"Primeiros passos", "tema": [u"Andar"],
     "descricao": u"Faça a Léia andar exatamente 30 cm para a frente, nem mais, nem menos!",
     "criterio": u"Andar para a frente com distância líquida de 30 cm (tolerância de 2 cm).",
     "avalia": av_5_01},
    {"id": "5_02", "turma": u"5º ano", "titulo": u"De volta ao começo", "tema": [u"Andar", u"Girar"],
     "descricao": u"Programe a Léia para avançar uma distância e depois voltar parando exatamente no ponto de partida. Dá pra voltar de mais de um jeito!",
     "criterio": u"A posição final deve estar a até 3 cm do ponto inicial (ida e volta de mesmo tamanho).",
     "avalia": av_5_02},
    {"id": "5_03", "turma": u"5º ano", "titulo": u"Quadrado perfeito", "tema": [u"Andar", u"Girar"],
     "descricao": u"Faça a Léia desenhar um quadrado perfeito no chão usando os blocos de Andar e Girar para a DIREITA: 4 lados iguais de pelo menos 10 cm, voltando ao ponto de partida.",
     "criterio": u"4 lados iguais para frente (pelo menos 10 cm) e 4 giros de 90° para a DIREITA, fechando no ponto inicial. Sugere Repetir se não usado.",
     "avalia": av_5_03},
    {"id": "5_04", "turma": u"5º ano", "titulo": u"Detetive de cores", "tema": [u"Sensor de Cor", u"Andar"],
     "descricao": u"Faça a Léia esperar até 10 segundos pela cor VERDE e, quando ela aparecer, andar 20 cm para a frente.",
     "criterio": u"Bloco Sensor de Cor com verde (3 s ou mais) seguido de Andar frente de 20 cm (±3).",
     "avalia": av_5_04},
    {"id": "5_05", "turma": u"5º ano", "titulo": u"Radar de bolso", "tema": [u"Ultrassônico", u"Se / Senão", u"Andar", u"Parar"],
     "descricao": u"Faça a Léia andar para a frente, mas quando o sensor ultrassônico detectar um objeto perto (menos de 20 cm), ela deve parar imediatamente!",
     "criterio": u"Andar para a frente e usar Se / Senão com ultrassônico 'menor que' (10 a 40 cm) acionando o bloco Parar ao detectar o obstáculo.",
     "avalia": av_5_05},
    {"id": "8_01", "turma": u"8º ano", "titulo": u"Triângulo com laço", "tema": [u"Repetir", u"Andar", u"Girar"],
     "descricao": u"Faça a Léia desenhar um triângulo equilátero (lados de 15 a 30 cm) usando o bloco Repetir, voltando ao ponto de partida.",
     "criterio": u"Repetir com 3 lados iguais e giros externos de 120° (soma 360°).",
     "avalia": av_8_01},
    {"id": "8_02", "turma": u"8º ano", "titulo": u"Zigue-zague", "tema": [u"Repetir", u"Andar", u"Girar"],
     "descricao": u"Use o Repetir para a Léia andar em zigue-zague: anda, vira para um lado, anda, vira para o outro, e assim por diante (pelo menos 3 vezes).",
     "criterio": u"Repetir (3+ vezes) com andar, girar à esquerda, andar e girar à direita, com giros de mesmo valor.",
     "avalia": av_8_02},
    {"id": "8_03", "turma": u"8º ano", "titulo": u"Desvio de obstáculos", "tema": [u"Repetir", u"Se / Senão", u"Ultrassônico"],
     "descricao": u"A Léia precisa passear sem bater. Se algo estiver perto (entre 10 e 40 cm), ela gira; senão, ela anda em passos curtos. Use Repetir para ela ficar vigiando.",
     "criterio": u"Repetir contendo Se/Senão com ultrassônico 'menor que' (10 a 40 cm), girar no 'Faça' e andar (até 30 cm) no 'Senão'.",
     "avalia": av_8_03},
    {"id": "8_04", "turma": u"8º ano", "titulo": u"Caça à cor vermelha", "tema": [u"Repetir", u"Se / Senão", u"Sensor de Cor"],
     "descricao": u"A Léia anda em passinhos procurando o VERMELHO. Quando vir a cor, ela dá meia-volta (180°). Use Repetir para ela procurar várias vezes.",
     "criterio": u"Repetir (3+) com Se/Senão de cor vermelha: 'Faça' com girar 180° e 'Senão' com andar para a frente.",
     "avalia": av_8_04},
    {"id": "8_05", "turma": u"8º ano", "titulo": u"Quadrado esperto", "tema": [u"Repetir", u"Andar", u"Girar"],
     "descricao": u"Desafio de economia! Faça o quadrado perfeito usando no máximo 3 blocos no total (contando o Repetir e os de dentro).",
     "criterio": u"Quadrado fechado (4 lados iguais, giros de 90°) com Repetir e no máximo 3 blocos.",
     "avalia": av_8_05},
]
DESAFIO_POR_ID = dict((d["id"], d) for d in DESAFIOS)

LIVRE = {"id": "livre", "turma": None, "titulo": u"Modo livre", "tema": [u"Todos os blocos"],
         "descricao": u"Sem desafio por enquanto! Monte o que quiser com os blocos e veja a Léia se mexer. Vale testar, errar e inventar.",
         "criterio": u"Sem avaliação: só os avisos de segurança e dicas de eficiência."}


def desafio_publico(d):
    return {"id": d["id"], "turma": d.get("turma"), "titulo": d["titulo"], "descricao": d["descricao"],
            "tema": d["tema"], "criterio": d["criterio"]}


def avisos_modo_livre(cor, programa):
    sq = squad_fala(cor)
    rep = achar_repeticao(programa)
    msgs = avisos_gerais(programa, sq)
    if rep and not tem_bloco(programa, "repetir"):
        msgs.append(("dica", u"Vi uma sequência se repetir, %s. Dá para agrupar com o bloco Repetir?" % sq))
    return msgs


def publicar_dica(cor, execucao):
    envio = execucao["envio"]
    pergunta = personalizar_dica(envio["desafio"], envio["programa"], envio["diagnostico"])
    with lock:
        if execucoes.get(cor) is execucao and envio["aula_versao"] == aula["versao"]:
            add_feedback(cor, u"Dica, Squad %s: %s" % (cor.capitalize(), pergunta), "dica", fase="fim")


# ------------------------------------------------------------------ aula (professor -> alunos)
def aula_publica(cor=None):
    with lock:
        a = dict(aula)
        prog = dict(progresso[cor]) if cor in progresso else None
    d = None
    if a["ativa"]:
        d = LIVRE if a["atividade"] == "livre" else DESAFIO_POR_ID.get(a["atividade"])
    resp = {
        "ativa": bool(a["ativa"] and d), "versao": a["versao"], "professor": a["professor"], "turma": a["turma"],
        "atividade": a["atividade"] if d else None,
        "modo": "espera" if not d else ("livre" if d["id"] == "livre" else "desafio"),
        "titulo": d["titulo"] if d else None, "descricao": d["descricao"] if d else None,
        "tema": d["tema"] if d else [],
    }
    if prog is not None and d:
        resp["concluido"] = prog["ok"]
        resp["tentativas"] = prog["tent"]
    return resp


# ------------------------------------------------------------------ servidor HTTP
class HandlerLeiaLab(BaseHTTPRequestHandler):
    timeout = 20          # conexão parada por mais de 20 s é descartada

    def log_message(self, format, *args):
        pass

    def _enviar_bytes(self, status, tipo_conteudo, dados, no_cache=False):
        self.send_response(status)
        self.send_header("Content-Type", tipo_conteudo)
        self.send_header("Content-Length", str(len(dados)))
        if no_cache:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(dados)

    def _enviar_json(self, obj, status=200):
        self._enviar_bytes(status, "application/json; charset=utf-8", json.dumps(obj).encode("utf-8"), no_cache=True)

    def _enviar_arquivo_html(self, caminho_arquivo):
        if not os.path.exists(caminho_arquivo):
            self._enviar_bytes(404, "text/plain; charset=utf-8",
                               ("%s nao encontrado (deixe o HTML na mesma pasta do servidor)" % os.path.basename(caminho_arquivo)).encode("utf-8"))
            return
        with open(caminho_arquivo, "rb") as f:
            self._enviar_bytes(200, "text/html; charset=utf-8", f.read(), no_cache=True)

    def _ler_json(self):
        try:
            tamanho = int(self.headers.get("Content-Length", 0))
            if not 0 < tamanho <= 65536:
                return {}
            dados = json.loads(self.rfile.read(tamanho).decode("utf-8"))
            return dados if isinstance(dados, dict) else {}
        except Exception:
            return {}

    def do_GET(self):
        parsed = urlparse(self.path)
        caminho = parsed.path
        qs = parse_qs(parsed.query)

        if caminho in ("/", "/aluno"):
            self._enviar_arquivo_html(ARQUIVO_ALUNO)

        elif caminho == "/professor":
            self._enviar_arquivo_html(ARQUIVO_PROFESSOR)

        elif caminho.endswith(".js") and caminho.count("/") == 1 and ".." not in caminho:
            # qualquer .js que esteja na MESMA pasta do servidor (Sortable, html5-qrcode...): tudo local
            arq_js = os.path.join(PASTA, os.path.basename(caminho))
            if os.path.isfile(arq_js):
                with open(arq_js, "rb") as f:
                    dados = f.read()
                self._enviar_bytes(200, "application/javascript; charset=utf-8", dados)
            else:
                print("AVISO: o navegador pediu %s mas o arquivo nao esta na pasta do servidor." % caminho)
                self._enviar_bytes(404, "text/plain", b"")

        elif caminho == "/status":
            with lock:
                online = (time.time() - robo["ultimo_contato"]) < ROBO_ONLINE_SEG
            ip = IP_SERVIDOR[0] or descobrir_ip_local()
            self._enviar_json({"servidor": True, "robo_online": online, "ip": ip,
                               "porta": PORTA_HTTP, "porta_https": PORTA_HTTPS if HTTPS_ATIVO[0] else None})

        elif caminho == "/api/aula":
            cor = (qs.get("squad", [""])[0] or "").lower()
            self._enviar_json(aula_publica(cor))

        elif caminho == "/api/desafios":
            turmas = {}
            for d in DESAFIOS:
                turmas.setdefault(d["turma"], []).append(desafio_publico(d))
            self._enviar_json({"turmas": turmas, "livre": desafio_publico(LIVRE)})

        elif caminho == "/api/professor/painel":
            with lock:
                idade = time.time() - robo["ultimo_contato"] if robo["ultimo_contato"] else None
                online = idade is not None and idade < ROBO_ONLINE_SEG
                r = {"online": online, "estado": robo["estado"] if online else "offline",
                     "equipe": robo["equipe"], "dist": robo["dist"] if online else None,
                     "cor": robo["cor"] if online else "nenhuma"}
                squads = {}
                for c in EQUIPES:
                    squads[c] = {"enviou": programas[c]["enviado_em"], "versao": programas[c]["id"],
                                 "tentativas": progresso[c]["tent"], "acertou": progresso[c]["ok"]}
            self._enviar_json({"robo": r, "squads": squads})

        elif caminho == "/api/sensores":
            with lock:
                idade = time.time() - robo["ultimo_contato"] if robo["ultimo_contato"] else None
                online = idade is not None and idade < ROBO_ONLINE_SEG
                resp = {"online": online, "dist": robo["dist"] if online else None,
                        "cor": robo["cor"] if online else "nenhuma",
                        "r": robo["r"], "g": robo["g"], "b": robo["b"],
                        "estado": robo["estado"] if online else "offline", "equipe": robo["equipe"]}
            self._enviar_json(resp)

        elif caminho == "/api/feedbacks":
            try:
                desde = int(qs.get("desde", ["0"])[0])
            except ValueError:
                desde = 0
            cor = (qs.get("squad", [""])[0] or "").lower()
            with lock:
                itens = [f for f in feedbacks if f["id"] > desde and (not cor or f["cor"] in (None, cor))]
                ultimo = feedbacks[-1]["id"] if feedbacks else 0
            self._enviar_json({"feedbacks": itens, "ultimo_id": ultimo, "agora": time.monotonic()})

        elif caminho.startswith("/pegar/"):
            cor = caminho.replace("/pegar/", "", 1).strip("/").lower()
            if cor not in programas:
                self._enviar_json({"erro": "equipe invalida"}, 404)
                return
            with lock:
                p = programas[cor]
                if p.get("aula_versao") == aula["versao"]:
                    corpo = {"id": p["id"], "programa": p["programa"], "tentativa": p["tentativa"]}
                else:
                    corpo = {"id": 0, "programa": [], "tentativa": None}
            print("[ESP32] Buscou o programa da equipe %s (#%d)" % (cor.upper(), corpo["id"]))
            self._enviar_json(corpo)

        else:
            self._enviar_bytes(404, "text/plain", b"Rota nao encontrada")

    def do_POST(self):
        caminho = urlparse(self.path).path

        if caminho == "/api/executar":
            self._post_executar()

        elif caminho == "/api/professor/aula":
            self._post_aula()

        elif caminho == "/parar":
            dados = self._ler_json()
            cor = cor_do_squad(dados.get("squad", ""))
            with lock:
                robo["parar_ate"] = time.time() + 3.0
            if cor:
                add_feedback(cor, u"Parada de emergência! Já estou parando, %s. Ufa, ainda bem que eu freio rápido!" % squad_fala(cor), "aviso")
            print("[ALUNO] Parar acionado")
            self._enviar_json({"ok": True})

        elif caminho == "/api/esp/telemetria":
            d = self._ler_json()
            agora = time.time()
            eq = (d.get("equipe") or "").lower()
            with lock:
                robo["ultimo_contato"] = agora
                robo["dist"] = d.get("dist")
                robo["cor"] = d.get("cor", "nenhuma")
                robo["r"] = d.get("r", 0)
                robo["g"] = d.get("g", 0)
                robo["b"] = d.get("b", 0)
                robo["estado"] = d.get("estado", "ocioso")
                robo["equipe"] = d.get("equipe")
                parar_agora = agora < robo["parar_ate"]
                if parar_agora:
                    robo["parar_ate"] = 0.0
                prog_id = programas[eq]["id"] if eq in programas else 0
                salvos = d.get("programas_salvos")
                atualizar = {}
                if isinstance(salvos, dict) and d.get("estado") != "executando":
                    for equipe, p in programas.items():
                        if p["tentativa"] and salvos.get(equipe) != p["tentativa"] and p["aula_versao"] == aula["versao"]:
                            atualizar[equipe] = {k: p[k] for k in ("id", "programa", "tentativa")}
            self._enviar_json({"parar": parar_agora, "prog_id": prog_id, "atualizar": atualizar})

        elif caminho == "/api/esp/evento":
            self._post_evento()

        else:
            self._enviar_json({"erro": "Rota nao encontrada"}, 404)

    # ---------------------------------------------------------- aluno envia programa
    def _post_executar(self):
        dados = self._ler_json()
        squad_nome = dados.get("squad", "")
        cor = cor_do_squad(squad_nome)
        if cor is None:
            self._enviar_json({"status": "bloqueado",
                               "mensagem": u"Escolha o seu squad (azul, vermelho ou verde) antes de enviar!"}, 400)
            return

        sq = squad_fala(cor)
        acoes = dados.get("acoes") or []

        try:
            if not acoes:
                raise ErroPrograma(u"Opa, %s, ainda não tem nenhum bloco! Monta a sequência pra eu me mexer." % sq, "aviso")
            programa = compilar_lista(acoes, sq, 0, [0])
            total = distancia_total(programa)
            if total > MAX_CM_TOTAL:
                raise ErroPrograma(fala(
                    u"Nossa, %s, o caminho é bem longo (%d cm no total)! Acho que vou andar demais e cair da mesa. Que tal diminuir?" % (sq, int(total)),
                    u"Uau, %s, esse caminho tá enorme (%d cm)! Sou desajeitada, vamos diminuir pra eu não me perder?" % (sq, int(total))))
        except ErroPrograma as erro:
            add_feedback(cor, erro.mensagem, erro.tipo)
            self._enviar_json({"status": "bloqueado", "mensagem": erro.mensagem, "cor": cor})
            return

        with lock:
            desafio = DESAFIO_POR_ID.get(aula["atividade"]) if aula["ativa"] else None
            acertou = None
            diagnostico = []
            equipe = "Squad %s" % cor.capitalize()
            mensagem = u"Programa recebido, %s! Selecione a equipe no robô e aperte o botão 2." % equipe
            if desafio:
                acertou, diagnostico = desafio["avalia"](programa, simular(programa), sq)
            envio = {
                "id": programas[cor]["id"] + 1,
                "tentativa": uuid.uuid4().hex,
                "programa": programa,
                "enviado_em": agora_hora(),
                "desafio": desafio,
                "aula_versao": aula["versao"],
                "acertou": acertou,
                "diagnostico": diagnostico,
            }
            programas[cor] = envio

        print("[ALUNO] %s: programa #%d salvo (%d blocos, ~%d cm)" % (
            equipe, envio["id"], len(programa), int(total)))
        self._enviar_json({"status": "sucesso", "mensagem": mensagem, "cor": cor})

    # ---------------------------------------------------------- professor muda a aula
    def _post_aula(self):
        d = self._ler_json()
        ativa = bool(d.get("ativa"))
        atividade = d.get("atividade")
        if ativa and (not isinstance(atividade, str) or (atividade != "livre" and atividade not in DESAFIO_POR_ID)):
            self._enviar_json({"status": "erro", "mensagem": u"Desafio desconhecido."}, 400)
            return
        with lock:
            aula["ativa"] = ativa
            aula["professor"] = d.get("professor") if ativa else None
            aula["turma"] = d.get("turma") if ativa else None
            aula["atividade"] = atividade if ativa else None
            aula["versao"] += 1
            execucoes.clear()
            for c in EQUIPES:
                progresso[c] = {"tent": 0, "ok": False, "ultima": None}
        if ativa:
            if atividade == "livre":
                add_feedback(None, u"O modo livre começou! Monta o que quiser que eu me mexo, mesmo se eu tropeçar no caminho.", "info")
            else:
                dd = DESAFIO_POR_ID[atividade]
                add_feedback(None, u"Novo desafio: %s! Eu sou meio desastrada, então conto com vocês pra me guiar." % dd["titulo"], "info")
            print("[PROFESSOR] Atividade '%s' ativada (%s, %s)" % (atividade, d.get("professor"), d.get("turma")))
        else:
            print("[PROFESSOR] Atividade encerrada")
        self._enviar_json({"status": "sucesso"})

    # ---------------------------------------------------------- eventos do ESP32
    def _iniciar_execucao(self, cor, tentativa, identificador):
        legado = identificador is None
        if not legado and (not isinstance(identificador, str) or len(identificador) != 32
                           or any(c not in "0123456789abcdef" for c in identificador)):
            return {"ok": False, "erro": "Identificador de execução inválido. Atualize o firmware."}
        if not tentativa:
            return {"ok": False, "erro": "Firmware sem identificador do programa. Grave o firmware da V5."}
        with lock:
            anterior = execucoes.get(cor)
            if anterior and anterior["id"] == identificador and not anterior["finalizada"]:
                if anterior["envio"]["tentativa"] == tentativa:
                    return anterior["confirmacao"]
            envio = programas[cor]
            if envio["tentativa"] != tentativa or envio["aula_versao"] != aula["versao"]:
                return {"ok": False, "erro": "Programa desatualizado. Envie novamente na atividade atual."}
            if anterior and not legado and anterior["id"] == identificador:
                return {"ok": False, "erro": "Esta execução já foi registrada."}
            equipe = "Squad %s" % cor.capitalize()
            acertou = envio["acertou"]
            if acertou is True:
                mensagem = "Execução iniciada, %s! Parabéns, o código atende ao desafio." % equipe
                tipo = "ok"
            elif acertou is False:
                mensagem = "Execução iniciada, %s! Quase lá. Prestem atenção ao que o robô faz." % equipe
                tipo = "erro"
            else:
                mensagem = "Execução iniciada, %s! Vou executar o programa em modo livre." % equipe
                tipo = "info"

            confirmacao = {"ok": True, "estado": "iniciado", "acertou": acertou, "mensagem": mensagem}
            execucoes[cor] = {"id": identificador, "envio": envio, "finalizada": False,
                             "confirmacao": confirmacao}
            add_feedback(cor, mensagem, tipo, fase="inicio")
            if envio["desafio"]:
                progresso[cor]["tent"] += 1
            else:
                for tipo, texto in avisos_modo_livre(cor, envio["programa"]):
                    add_feedback(cor, texto, tipo)
            print("[ESP32] %s Programa #%d%s" % (mensagem, envio["id"], " (firmware V5 anterior)" if legado else ""), flush=True)
            return confirmacao

    def _post_evento(self):
        d = self._ler_json()
        equipe = d.get("equipe")
        cor = equipe.lower() if isinstance(equipe, str) else ""
        ev = d.get("evento")
        detalhe = d.get("detalhe")
        det = detalhe if isinstance(detalhe, str) else ""
        if cor not in programas:
            self._enviar_json({"ok": False}, 400)
            return
        tentativa = d.get("tentativa")
        identificador = d.get("execucao")
        if ev == "inicio":
            confirmacao = self._iniciar_execucao(cor, tentativa, identificador)
            if not confirmacao["ok"]:
                print("[ESP32] Início recusado (%s): %s" % (cor, confirmacao["erro"]), flush=True)
            self._enviar_json(confirmacao, 200 if confirmacao["ok"] else 409)
            return

        consulta = None
        with lock:
            execucao = execucoes.get(cor)
            corresponde = (execucao and execucao["id"] == identificador
                           and execucao["envio"]["tentativa"] == tentativa)
            if not corresponde and ev in ("fim", "parou_bloco", "abortado"):
                print("[ESP32] Fim ignorado (%s): não corresponde a um início confirmado." % cor, flush=True)
            if corresponde and execucao["finalizada"]:
                corresponde = False
            desafio = corresponde and execucao["envio"]["desafio"]
            if corresponde and ev in ("fim", "parou_bloco", "abortado"):
                execucao["finalizada"] = True
                print("[ESP32] Execução encerrada (%s, programa #%d): %s" %
                      (cor, execucao["envio"]["id"], ev), flush=True)
                if desafio:
                    if not execucao["envio"]["acertou"]:
                        consulta = execucao
                    elif ev == "abortado":
                        add_feedback(cor, "Execução interrompida. Apertem o botão 2 para tentar de novo.", "aviso", fase="fim")
                    else:
                        progresso[cor]["ok"] = True
                        add_feedback(cor, "Muito bem, Squad %s! Desafio concluído. Quando o professor liberar, sigam para o próximo desafio!" % cor.capitalize(), "ok", fase="fim")

        if desafio or (ev != "vazio" and not corresponde):
            if consulta:
                threading.Thread(target=publicar_dica, args=(cor, consulta), daemon=True).start()
            self._enviar_json({"ok": True})
            return

        sq = squad_fala(cor)

        if ev == "fim":
            add_feedback(cor, fala(
                u"Terminei, %s! Deu certo ou vamos ajustar alguma coisa?" % sq,
                u"Programa concluído, %s! Cheguei inteira, hehe. Fiz o que o desafio pedia?" % sq), "ok")
        elif ev == "abortado":
            add_feedback(cor, u"Parei na hora, %s! Quando quiser, ajusta os blocos e me chama de novo." % sq, "aviso")
        elif ev == "parou_bloco":
            add_feedback(cor, fala(
                u"Parei, %s! O bloco Parar me desligou, exatamente como pedido." % sq,
                u"Fui desligada pelo bloco Parar, %s! Obedeci direitinho, e sem tropeçar." % sq), "ok")
        elif ev == "vazio":
            add_feedback(cor, u"%s, ainda não recebi nenhum programa seu! Envia pelo computador e aperta o botão 2 de novo." % sq.capitalize(), "aviso")
        elif ev == "cor_nao_achada":
            texto = fala(
                u"Ainda não achei a cor %s, %s. Será que se tentarmos outra funciona? Meus olhinhos também se confundem com a luz da sala!" % (det, sq),
                u"Procurei, procurei e nada da cor %s, %s! Será que tentamos outra cor ou chegamos mais perto dela?" % (det, sq))
            add_feedback(cor, texto, "dica")
        elif ev == "obstaculo_nao_visto":
            valor = det[1:] if det[:1] in ("<", ">") else det
            if det[:1] == "<":
                texto = u"Esperei, esperei e nada chegou a menos de %s cm, %s! Será que dá pra aumentar essa distância um pouquinho?" % (valor, sq)
            else:
                texto = u"Esperei e nada ficou a mais de %s cm, %s! Será que tentamos uma distância diferente?" % (valor, sq)
            add_feedback(cor, texto, "dica")
        print("[ESP32] Evento '%s' da equipe %s %s" % (ev, cor.upper(), det))
        self._enviar_json({"ok": True})


# ------------------------------------------------------------------ rede / HTTPS (necessário para a câmera)
IP_SERVIDOR = [None]


def _ip_privado(ip):
    return (ip.startswith("192.168.") or ip.startswith("10.") or
            any(ip.startswith("172.%d." % n) for n in range(16, 32)))


def descobrir_ip_local():
    """Descobre o IP do PC na rede local SEM precisar de internet.
    (o 'connect' em UDP não envia nada: só pergunta ao sistema qual placa de rede seria usada)"""
    candidatos = []
    alvos = (u"8.8.8.8", u"192.168.255.255", u"10.255.255.255", u"172.31.255.255", u"169.254.255.255")
    for alvo in alvos:
        try:
            sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sk.connect((alvo, 1))
            ip = sk.getsockname()[0]
            sk.close()
            if ip and not ip.startswith("127.") and not ip.startswith("0."):
                candidatos.append(ip)
        except Exception:
            pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip and not ip.startswith("127."):
                candidatos.append(ip)
    except Exception:
        pass
    for ip in candidatos:          # prefere endereço de rede local (roteador / hotspot)
        if _ip_privado(ip):
            return ip
    return candidatos[0] if candidatos else "127.0.0.1"


class ServidorSilencioso(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def handle_error(self, request, client_address):
        pass            # navegador fechou a conexão / recusou o certificado: sem barulho no terminal


class ServidorSeguro(ServidorSilencioso):
    """HTTPS. O 'aperto de mão' TLS acontece na thread de cada conexão, então um navegador
    que abre a conexão e desiste não trava o servidor para os outros alunos."""
    contexto = None

    def get_request(self):
        conexao, endereco = self.socket.accept()
        conexao.settimeout(20)
        return self.contexto.wrap_socket(conexao, server_side=True, do_handshake_on_connect=False), endereco


HTTPS_ATIVO = [False]
ARQ_CERT = os.path.join(PASTA, "leialab_cert.pem")
ARQ_CHAVE = os.path.join(PASTA, "leialab_chave.pem")
ARQ_CERT_IP = os.path.join(PASTA, "leialab_cert.ip")


def preparar_certificado(ip):
    """Certificado autoassinado (vale para localhost e para o IP atual). Refeito se o IP mudar."""
    if os.path.exists(ARQ_CERT) and os.path.exists(ARQ_CHAVE) and os.path.exists(ARQ_CERT_IP):
        try:
            if open(ARQ_CERT_IP).read().strip() == ip:
                return True
        except Exception:
            pass
    try:
        comando = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "825",
                   "-keyout", ARQ_CHAVE, "-out", ARQ_CERT, "-subj", "/CN=LeiaLab",
                   "-addext", "subjectAltName=IP:%s,IP:127.0.0.1,DNS:localhost" % ip]
        subprocess.check_call(comando, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        open(ARQ_CERT_IP, "w").write(ip)
        return True
    except Exception:
        pass
    try:  # alternativa: biblioteca 'cryptography' (pip install cryptography)
        import datetime
        import ipaddress
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
        chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, u"LeiaLab")])
        agora = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome)
                .public_key(chave.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(agora - datetime.timedelta(days=1))
                .not_valid_after(agora + datetime.timedelta(days=825))
                .add_extension(x509.SubjectAlternativeName([
                    x509.IPAddress(ipaddress.ip_address(u"%s" % ip)),
                    x509.IPAddress(ipaddress.ip_address(u"127.0.0.1")),
                    x509.DNSName(u"localhost")]), critical=False)
                .sign(chave, hashes.SHA256()))
        open(ARQ_CHAVE, "wb").write(chave.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
        open(ARQ_CERT, "wb").write(cert.public_bytes(serialization.Encoding.PEM))
        open(ARQ_CERT_IP, "w").write(ip)
        return True
    except Exception:
        return False


def iniciar_https(ip):
    if not preparar_certificado(ip):
        print("AVISO: nao consegui criar o certificado HTTPS (instale o OpenSSL ou rode: pip install cryptography).")
        print("       Sem HTTPS a camera so abre em http://localhost:%d (neste PC)." % PORTA_HTTP)
        return
    try:
        servidor = ServidorSeguro(("0.0.0.0", PORTA_HTTPS), HandlerLeiaLab)
        if hasattr(ssl, "PROTOCOL_TLS_SERVER"):
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        else:
            ctx = ssl.SSLContext(ssl.PROTOCOL_SSLv23)
        ctx.load_cert_chain(ARQ_CERT, ARQ_CHAVE)
        servidor.contexto = ctx
        t = threading.Thread(target=servidor.serve_forever)
        t.daemon = True
        t.start()
        HTTPS_ATIVO[0] = True
    except Exception as e:
        print("AVISO: HTTPS nao iniciou (%s)." % e)


JS_NECESSARIOS = ("Sortable.min.js", "html5-qrcode.min.js")


if __name__ == "__main__":
    for arq in (ARQUIVO_ALUNO, ARQUIVO_PROFESSOR):
        if not os.path.exists(arq):
            print("ATENCAO: nao achei %s. Deixe o HTML na mesma pasta deste arquivo." % os.path.basename(arq))
    for js in JS_NECESSARIOS:
        if not os.path.exists(os.path.join(PASTA, js)):
            print("ATENCAO: falta %s nesta pasta (sem ele o aluno nao funciona offline)." % js)

    ip = sys.argv[1] if len(sys.argv) > 1 else (os.environ.get("LEIALAB_IP") or descobrir_ip_local())
    IP_SERVIDOR[0] = ip
    if ip.startswith("127."):
        print("AVISO: nao achei o IP da rede. Conecte o PC ao Wi-Fi/roteador ou rode: python app_esp32.py 192.168.X.X")
    iniciar_https(ip)
    print("=========================================================")
    print("Alunos:           http://%s:%d/aluno" % (ip, PORTA_HTTP))
    if HTTPS_ATIVO[0]:
        print("Alunos (CAMERA/MIC): https://%s:%d/aluno   <- use este para a camera e o microfone" % (ip, PORTA_HTTPS))
        print("   (o navegador avisa 'conexao nao e particular': Avancado > Continuar)")
    print("Professor:        http://%s:%d/professor" % (ip, PORTA_HTTP))
    print("Coloque no ESP32: SERVIDOR_URL = \"http://%s:%d\"" % (ip, PORTA_HTTP))
    print("=========================================================")
    servidor = ServidorSilencioso(("0.0.0.0", PORTA_HTTP), HandlerLeiaLab)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor encerrado.")
