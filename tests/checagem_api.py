"""
Checagem rapida da API de visao, sem servidor e sem OpenAI.

Usa o TestClient do FastAPI (httpx, ja no requirements) contra o proprio app.
Chama so' as rotas gratuitas e locais: /, /detect-color e /validate-clothing.
O /analyze-clothing (pago) e o /remove-background (pesado) so' entram nas
checagens de seguranca, que recusam o pedido antes de qualquer processamento.
O Cognito e' simulado: nenhuma chamada sai para a AWS nem para a OpenAI.

Rodar da raiz do repositorio, com o venv ativo:

    python tests/checagem_api.py

O CLIP e' lido do cache local (HF_HUB_OFFLINE=1): a checagem nao precisa de
internet. Sai com codigo 1 se alguma checagem obrigatoria falhar. A cor
esperada de cada foto e' so' um aviso: a familia certa na mira e' ~64%.
"""

import io
import os
import sys
from pathlib import Path

# Sem internet: o modelo ja' esta' no cache do Hugging Face.
os.environ.setdefault("HF_HUB_OFFLINE", "1")

# Configuracao de seguranca so' da checagem, independente do .env: a chave e o
# user pool sao de mentira, e o Cognito nunca e' chamado (ver checa_seguranca).
CHAVE_DE_TESTE = "chave-de-teste-da-checagem"
POOL_DE_TESTE = "us-east-2_Checagem"
os.environ["VISION_API_KEY"] = CHAVE_DE_TESTE
os.environ["COGNITO_USER_POOL_ID"] = POOL_DE_TESTE

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import base64  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from src.api import seguranca  # noqa: E402
from src.api.main import app  # noqa: E402  (carrega o CLIP: alguns segundos)
from src.color_detection.coloradd import SYMBOLS  # noqa: E402

IMAGENS = RAIZ / "tests" / "images"
EVAL = RAIZ / "tests" / "eval" / "images"

SIMBOLOS_OFICIAIS = {f"COLORADD_{codigo}" for codigo in SYMBOLS}
AVISOS_DE_LUZ = {None, "LOW_LIGHT", "HIGH_LIGHT", "LOW_CONFIDENCE"}

falhas: list[str] = []
avisos: list[str] = []


def confere(condicao: bool, mensagem: str):
    print(("  ok    " if condicao else "  FALHA ") + mensagem)
    if not condicao:
        falhas.append(mensagem)


def avisa(condicao: bool, mensagem: str):
    print(("  ok    " if condicao else "  aviso ") + mensagem)
    if not condicao:
        avisos.append(mensagem)


CABECALHO_DO_BACK = {"X-Zyra-Chave": CHAVE_DE_TESTE}


def envia(
    cliente: TestClient, rota: str, conteudo: bytes, nome="foto.jpg", params=None,
    cabecalhos=CABECALHO_DO_BACK,
):
    return cliente.post(
        rota,
        files={"file": (nome, io.BytesIO(conteudo), "image/jpeg")},
        params=params or {},
        headers=cabecalhos,
    )


def token_falso(**mudancas) -> str:
    """JWT no formato do Cognito, sem assinatura valida (o Cognito e' simulado)."""
    conteudo = {
        "iss": f"https://cognito-idp.us-east-2.amazonaws.com/{POOL_DE_TESTE}",
        "token_use": "access",
        "exp": time.time() + 3600,
        "sub": "pessoa-de-teste",
        **mudancas,
    }

    def parte(dados: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(dados).encode()).decode().rstrip("=")

    return f"{parte({'alg': 'RS256'})}.{parte(conteudo)}.assinatura"


def checa_seguranca(cliente: TestClient):
    print("\nseguranca")
    foto = (IMAGENS / "test-03-light-yellow.jpg").read_bytes()

    # O Cognito e' simulado: aceita so' os tokens desta lista e conta as consultas.
    aceitos: set[str] = set()
    consultas = []
    original = seguranca._pergunta_ao_cognito

    def cognito_simulado(token, regiao):
        consultas.append(regiao)
        return token in aceitos

    seguranca._pergunta_ao_cognito = cognito_simulado
    seguranca._cache.clear()
    try:
        for rota in ["/detect-color", "/validate-clothing", "/remove-background", "/analyze-clothing"]:
            resposta = envia(cliente, rota, foto, cabecalhos={})
            confere(resposta.status_code == 401, f"{rota} sem chave nem login: 401 (veio {resposta.status_code})")

        resposta = envia(cliente, "/analyze-clothing", foto, cabecalhos={"X-Zyra-Chave": "chave-errada"})
        confere(resposta.status_code == 401, f"/analyze-clothing com chave errada: 401 (veio {resposta.status_code})")

        valido = token_falso()
        aceitos.add(valido)
        login = {"Authorization": f"Bearer {valido}"}

        resposta = envia(cliente, "/detect-color", foto, cabecalhos=login)
        confere(resposta.status_code == 200, f"/detect-color com login valido: 200 (veio {resposta.status_code})")
        confere(consultas == ["us-east-2"], "regiao tirada do id do user pool")

        envia(cliente, "/detect-color", foto, cabecalhos=login)
        confere(len(consultas) == 1, "segundo pedido com o mesmo token nao consulta o Cognito (cache)")

        resposta = envia(cliente, "/analyze-clothing", foto, cabecalhos=login)
        confere(resposta.status_code == 401, "/analyze-clothing com login do app: 401 (so' o back usa a rota paga)")

        recusado = token_falso(sub="revogado")
        resposta = envia(cliente, "/detect-color", foto, cabecalhos={"Authorization": f"Bearer {recusado}"})
        confere(resposta.status_code == 401, "token recusado pelo Cognito: 401")

        consultas.clear()
        for descricao, token in [
            ("token vencido", token_falso(exp=time.time() - 10)),
            ("token de outro user pool", token_falso(iss="https://cognito-idp.us-east-2.amazonaws.com/us-east-2_Outro")),
            ("id token no lugar do access token", token_falso(token_use="id")),
            ("texto que nao e' JWT", "abc"),
        ]:
            aceitos.add(token)  # mesmo que o Cognito aceitasse, a visao recusa antes
            resposta = envia(cliente, "/detect-color", foto, cabecalhos={"Authorization": f"Bearer {token}"})
            confere(resposta.status_code == 401, f"{descricao}: 401 (veio {resposta.status_code})")
        confere(consultas == [], "tokens invalidos sao recusados sem consultar o Cognito")
    finally:
        seguranca._pergunta_ao_cognito = original
        seguranca._cache.clear()

    for rota in ["/docs", "/redoc", "/openapi.json"]:
        confere(cliente.get(rota).status_code == 404, f"{rota} desligado: 404")

    grande = b"0" * (15 * 1024 * 1024 + 1)
    resposta = envia(cliente, "/detect-color", grande)
    confere(resposta.status_code == 413, f"imagem acima de 15 MB: 413 (veio {resposta.status_code})")

    chave = os.environ.pop("VISION_API_KEY")
    try:
        resposta = envia(cliente, "/analyze-clothing", foto)
        confere(resposta.status_code == 503, "sem VISION_API_KEY no .env: 503 (fechado, nao aberto)")
    finally:
        os.environ["VISION_API_KEY"] = chave


def checa_detect_color(cliente: TestClient):
    print("\n/detect-color")
    esperados = {
        "test-01-light-grey.jpg": {"COLORADD_CINZA_CLARO"},
        "test-02-light-pink.jpg": {"COLORADD_VERMELHO_CLARO", "COLORADD_ROXO_CLARO"},
        "test-03-light-yellow.jpg": {"COLORADD_AMARELO_CLARO"},
    }

    for nome, simbolos in esperados.items():
        resposta = envia(cliente, "/detect-color", (IMAGENS / nome).read_bytes())
        confere(resposta.status_code == 200, f"{nome}: status 200 (veio {resposta.status_code})")
        if resposta.status_code != 200:
            continue
        corpo = resposta.json()
        confere(
            {"colorName", "hex", "colorAddSymbol", "rgb", "confidence", "warningCode"} <= corpo.keys(),
            f"{nome}: todos os campos",
        )
        confere(corpo["colorAddSymbol"] in SIMBOLOS_OFICIAIS, f"{nome}: simbolo entre os 27 oficiais")
        hex_ = corpo["hex"]
        confere(
            isinstance(hex_, str) and len(hex_) == 7 and hex_.startswith("#"),
            f"{nome}: hex no formato #RRGGBB ({hex_})",
        )
        confere(
            isinstance(corpo["rgb"], list) and len(corpo["rgb"]) == 3,
            f"{nome}: rgb com 3 valores",
        )
        confere(0 <= corpo["confidence"] <= 1, f"{nome}: confianca entre 0 e 1")
        confere(corpo["warningCode"] in AVISOS_DE_LUZ, f"{nome}: warningCode conhecido")
        avisa(
            corpo["colorAddSymbol"] in simbolos,
            f"{nome}: cor esperada {sorted(simbolos)} (veio {corpo['colorAddSymbol']})",
        )

    # A mira ja' recortada pelo app (regiao=mira).
    resposta = envia(
        cliente, "/detect-color", (IMAGENS / "test-03-light-yellow.jpg").read_bytes(),
        params={"regiao": "mira"},
    )
    confere(resposta.status_code == 200, "regiao=mira: status 200")

    # Imagens invalidas: 400 com mensagem, nunca 500.
    foto = (IMAGENS / "test-01-light-grey.jpg").read_bytes()
    for descricao, conteudo in [
        ("arquivo vazio", b""),
        ("texto no lugar da imagem", b"nao e imagem"),
        ("JPEG cortado pela metade", foto[: len(foto) // 2]),
    ]:
        resposta = envia(cliente, "/detect-color", conteudo)
        confere(resposta.status_code == 400, f"{descricao}: 400 (veio {resposta.status_code})")


def checa_validate_clothing(cliente: TestClient):
    print("\n/validate-clothing")
    casos = [
        (IMAGENS / "test-05-tenis.jpg", True, {"CALCADO", None}),
        (IMAGENS / "test-06-jaqueta.jpg", True, {"CIMA", None}),
        (EVAL / "16-short-vinho.jpg", True, {"BAIXO", None}),
        (EVAL / "02-vestido-xadrez.jpg", True, {"VESTIDO", None}),
        (EVAL / "01-gravata-cinza-estampada.jpg", False, None),
        (EVAL / "03-gravata-vinho-estampada.jpg", False, None),
    ]

    for caminho, e_roupa, tipos in casos:
        if not caminho.exists():
            avisa(False, f"{caminho.name}: foto nao encontrada, pulada")
            continue
        resposta = envia(cliente, "/validate-clothing", caminho.read_bytes())
        confere(resposta.status_code == 200, f"{caminho.name}: status 200")
        if resposta.status_code != 200:
            continue
        corpo = resposta.json()
        confere({"isClothing", "confidence", "reason"} <= corpo.keys(), f"{caminho.name}: campos")
        avisa(
            corpo["isClothing"] is e_roupa,
            f"{caminho.name}: isClothing={e_roupa} (veio {corpo['isClothing']}, {corpo.get('reason')})",
        )
        if e_roupa and corpo["isClothing"]:
            avisa(corpo.get("tipo") in tipos, f"{caminho.name}: tipo {sorted(t or '-' for t in tipos)} (veio {corpo.get('tipo')})")
        if not e_roupa and not corpo["isClothing"]:
            confere(corpo["reason"] in {"NOT_CLOTHING", "PERSON_DETECTED"}, f"{caminho.name}: reason conhecido")

    resposta = envia(cliente, "/validate-clothing", b"nao e imagem")
    confere(resposta.status_code == 400, f"texto no lugar da imagem: 400 (veio {resposta.status_code})")


def main():
    with TestClient(app) as cliente:
        print("/")
        confere(cliente.get("/").status_code == 200, "health check")
        checa_seguranca(cliente)
        checa_detect_color(cliente)
        checa_validate_clothing(cliente)

    print(f"\n{len(falhas)} falha(s), {len(avisos)} aviso(s).")
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
