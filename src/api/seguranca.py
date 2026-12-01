"""
Quem pode chamar a API de visao.

A visao escuta na rede (o celular precisa alcanca-la), entao sem esta
checagem qualquer aparelho no mesmo Wi-Fi conseguiria usa-la -- inclusive o
/analyze-clothing, que gasta a OpenAI.

Dois jeitos de entrar:

- o back, com a chave compartilhada no cabecalho X-Zyra-Chave
  (VISION_API_KEY, a mesma nos .env do back e da visao);
- o app, com o access token do Cognito de quem esta logado
  (Authorization: Bearer <token>). O token e conferido no proprio Cognito
  (GetUser), pelo httpx que ja esta no requirements, sem biblioteca nova.
  Um token valido fica guardado por ate 5 minutos, para a leitura de cor a
  cada 800 ms nao consultar o Cognito toda vez.

Sem a configuracao no .env, a visao recusa (503) em vez de ficar aberta: um
esquecimento aparece na hora, e nao vira uma porta aberta silenciosa.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import threading
import time

import httpx
from dotenv import load_dotenv
from fastapi import Header, HTTPException

load_dotenv()

logger = logging.getLogger(__name__)

# Por quanto tempo um token conferido vale sem perguntar de novo ao Cognito.
VALIDADE_DO_CACHE_S = 300
TEMPO_LIMITE_COGNITO_S = 5

_cache: dict[str, float] = {}
_trava = threading.Lock()


def _nao_autorizado(mensagem: str = "Acesso não autorizado."):
    return HTTPException(status_code=401, detail=mensagem)


def _sem_configuracao(variavel: str):
    logger.error("%s ausente no .env da visao: a rota recusa todos os pedidos.", variavel)
    return HTTPException(
        status_code=503,
        detail="A API de visão está sem configuração de segurança.",
    )


def _chave_do_back_confere(chave_recebida: str | None) -> bool:
    chave = os.getenv("VISION_API_KEY")
    if not chave:
        raise _sem_configuracao("VISION_API_KEY")
    if not chave_recebida:
        return False
    return hmac.compare_digest(chave_recebida.encode(), chave.encode())


def _conteudo_do_token(token: str) -> dict:
    """Le o conteudo do JWT sem conferir a assinatura (quem confere e' o Cognito)."""
    try:
        parte = token.split(".")[1]
        parte += "=" * (-len(parte) % 4)
        return json.loads(base64.urlsafe_b64decode(parte))
    except Exception:
        raise _nao_autorizado()


def _pergunta_ao_cognito(token: str, regiao: str) -> bool:
    """True se o Cognito aceita o token; False se recusa (vencido, revogado, falso)."""
    try:
        resposta = httpx.post(
            f"https://cognito-idp.{regiao}.amazonaws.com/",
            headers={
                "Content-Type": "application/x-amz-json-1.1",
                "X-Amz-Target": "AWSCognitoIdentityProviderService.GetUser",
            },
            content=json.dumps({"AccessToken": token}),
            timeout=TEMPO_LIMITE_COGNITO_S,
        )
    except httpx.HTTPError as erro:
        logger.error("Nao foi possivel falar com o Cognito para conferir o login: %s", erro)
        raise HTTPException(
            status_code=503,
            detail="Não foi possível conferir o login agora. Tente de novo em instantes.",
        )

    if resposta.status_code == 200:
        return True
    if resposta.status_code == 400:
        # NotAuthorizedException e parecidos: token vencido, revogado ou falso.
        return False

    logger.error("Cognito respondeu %s ao conferir o login.", resposta.status_code)
    raise HTTPException(
        status_code=503,
        detail="Não foi possível conferir o login agora. Tente de novo em instantes.",
    )


def _token_do_app_confere(authorization: str | None) -> bool:
    if not authorization or not authorization.startswith("Bearer "):
        return False

    pool = os.getenv("COGNITO_USER_POOL_ID")
    if not pool:
        raise _sem_configuracao("COGNITO_USER_POOL_ID")
    # O id do user pool comeca pela regiao: "us-east-2_AbCdEf".
    regiao = pool.split("_")[0]

    token = authorization.removeprefix("Bearer ").strip()
    chave_do_cache = hashlib.sha256(token.encode()).hexdigest()
    agora = time.time()

    with _trava:
        if _cache.get(chave_do_cache, 0) > agora:
            return True

    conteudo = _conteudo_do_token(token)
    # Token de outro user pool, ou o id token no lugar do access token.
    if conteudo.get("iss") != f"https://cognito-idp.{regiao}.amazonaws.com/{pool}":
        return False
    if conteudo.get("token_use") != "access":
        return False
    expira_em = float(conteudo.get("exp", 0))
    if expira_em <= agora:
        return False

    if not _pergunta_ao_cognito(token, regiao):
        return False

    with _trava:
        # Limpa os vencidos para o cache nao crescer sem fim.
        for chave in [c for c, validade in _cache.items() if validade <= agora]:
            del _cache[chave]
        _cache[chave_do_cache] = min(expira_em, agora + VALIDADE_DO_CACHE_S)
    return True


def exigir_back(x_zyra_chave: str | None = Header(default=None)):
    """So' o back (chave compartilhada). Usado na rota paga, o /analyze-clothing."""
    if not _chave_do_back_confere(x_zyra_chave):
        raise _nao_autorizado()


def exigir_back_ou_login(
    x_zyra_chave: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
):
    """O back (chave) ou o app de alguem logado (token do Cognito)."""
    if x_zyra_chave and _chave_do_back_confere(x_zyra_chave):
        return
    if _token_do_app_confere(authorization):
        return
    raise _nao_autorizado("Faça login para usar a câmera.")
