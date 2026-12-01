import logging

from fastapi import Depends, FastAPI, File, HTTPException, Response, UploadFile

from src.api.seguranca import exigir_back, exigir_back_ou_login
from src.background_removal.remove_background import remove_background

from src.clothing_analysis.analyze_clothing import analyze_clothing
from src.clothing_analysis.validate_clothing import validate_clothing
from src.color_detection.detect_color import detect_dominant_color

logger = logging.getLogger(__name__)

# Sem a documentacao automatica (/docs, /redoc, /openapi.json): ela mostraria
# as rotas a qualquer um na rede. Quem chama a API e' o app e o back.
app = FastAPI(title="ZYRA Vision API", docs_url=None, redoc_url=None, openapi_url=None)

# Maior foto aceita. Uma foto de celular tem de 2 a 4 MB, e o back aceita
# ate' 10 MB no cadastro; acima disso a imagem nem e' lida.
TAMANHO_MAXIMO = 15 * 1024 * 1024


def ler_imagem(file: UploadFile) -> bytes:
    conteudo = file.file.read(TAMANHO_MAXIMO + 1)
    if len(conteudo) > TAMANHO_MAXIMO:
        raise HTTPException(status_code=413, detail="Imagem grande demais (máximo de 15 MB).")
    return conteudo

# NOTA SOBRE `def` EM VEZ DE `async def`
#
# Tudo o que estes endpoints fazem e' bloqueante: CLIP e torch, OpenCV e o
# cliente da OpenAI sao sincronos. Declarados como `async def`, eles rodariam
# dentro do laco de eventos e o prenderiam -- o servidor pararia de atender
# QUALQUER outra requisicao ate' terminar.
#
# Com a analise da peca levando de 5 a 16 segundos, o loop da camera (que le a
# cor a cada 800ms) estouraria o tempo enquanto um cadastro estivesse em curso.
#
# Declarados como `def` comum, o FastAPI executa cada um numa thread do pool e
# o laco de eventos continua livre para atender as demais chamadas.


@app.get("/")
def health_check():
    return {"message": "ZYRA Vision API funcionando"}


@app.post("/detect-color", dependencies=[Depends(exigir_back_ou_login)])
def detect_color(file: UploadFile = File(...), regiao: str = "foto"):
    """
    regiao=mira: o app ja mandou so' a area da mira (o recorte central de
    CROP_RATIO), alguns KB em vez da foto inteira. Sem o parametro, o recorte
    e' feito aqui, como antes.
    """
    image_bytes = ler_imagem(file)

    try:
        return detect_dominant_color(image_bytes, ja_recortada=regiao == "mira")
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.post("/validate-clothing", dependencies=[Depends(exigir_back_ou_login)])
def validate_clothing_endpoint(file: UploadFile = File(...)):
    image_bytes = ler_imagem(file)

    try:
        return validate_clothing(image_bytes)
    except Exception as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.post("/analyze-clothing", dependencies=[Depends(exigir_back)])
def analyze_clothing_endpoint(file: UploadFile = File(...)):
    """
    Descreve a peca com a OpenAI usando os codigos de taxonomy.py.

    E' a unica chamada paga do servico, por isso so' e' usada quando a pessoa
    toca em "Cadastrar nova peca" -- nunca ao tirar a foto. A foto ja' passou
    pelo /validate-clothing antes de chegar aqui.

    So' o back chama esta rota (chave X-Zyra-Chave): o app nunca a usa direto.
    """
    image_bytes = ler_imagem(file)

    try:
        return analyze_clothing(image_bytes)
    except ValueError as error:
        # Imagem ilegivel ou resposta da IA fora do formato.
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        # OpenAI fora do ar, chave ausente, limite de uso.
        logger.exception("Falha ao analisar as caracteristicas da peca: %s", error)
        raise HTTPException(
            status_code=503,
            detail="Nao foi possivel analisar a peca agora.",
        )


@app.post("/remove-background", dependencies=[Depends(exigir_back_ou_login)])
def remove_background_endpoint(file: UploadFile = File(...)):
    """
    Devolve a peca sem fundo (image/webp com transparencia), recortada no
    tamanho dela. Os pixels da peca nao mudam: so' o fundo sai.

    422 quando o modelo nao acha a peca: quem chama mantem a foto original.
    """
    image_bytes = ler_imagem(file)

    try:
        return Response(content=remove_background(image_bytes), media_type="image/webp")
    except ValueError as error:
        status = 400 if str(error) == "Imagem inválida" else 422
        raise HTTPException(status_code=status, detail=str(error))

