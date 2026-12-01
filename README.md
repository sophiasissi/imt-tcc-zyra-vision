# imt-tcc-zyra-vision

API de visão computacional do **ZYRA**, assistente de vestuário para pessoas com daltonismo (TCC de Ciência da Computação do Instituto Mauá de Tecnologia).

| Repositório | Papel |
|---|---|
| [`imt-tcc-zyra`](https://github.com/sophiasissi/imt-tcc-zyra) | App mobile (Expo / React Native) |
| [`imt-tcc-zyra-back`](https://github.com/sophiasissi/imt-tcc-zyra-back) | API central (NestJS) |
| `imt-tcc-zyra-vision` (este) | Visão computacional (FastAPI) |

## Rotas

| Rota | Quem chama | O que faz |
|---|---|---|
| `POST /detect-color` | app (câmera, a cada 0,8 s) | Cor dominante do centro da imagem, com o nome e o símbolo **ColorADD**. Recorte central + k-means + tabela de nomes de cor de van de Weijer et al. (2009). Gratuita e local. |
| `POST /validate-clothing` | app | Confere se a foto é de uma peça de roupa (CLIP zero-shot, `openai/clip-vit-base-patch32`, local) e diz se é de cima, de baixo ou calçado. |
| `POST /remove-background` | app e back | Peça sem fundo (WebP com transparência), com U2-Net (`rembg`), local. |
| `POST /analyze-clothing` | só o back | Descreve a peça com o gpt-4.1-mini (OpenAI), com os códigos de `src/clothing_analysis/taxonomy.py`: categoria, cores ColorADD, estilo, estampa, tecido, aquecimento, ocasiões e detalhes (decote, comprimento, salto, alfaiataria). É a única rota paga. |
| `GET /` | qualquer um | Saúde do serviço. |

Todas as rotas `POST` recebem a imagem em `multipart/form-data`, no campo `file` (máximo de 15 MB).

## Segurança

A visão escuta na rede local (o celular precisa alcançá-la), então só atende quem se identifica (`src/api/seguranca.py`):

- o **back**, com a chave compartilhada no cabeçalho `X-Zyra-Chave` (`VISION_API_KEY`);
- o **app**, com o access token do Cognito de quem está logado (`Authorization: Bearer`). O token é conferido no próprio Cognito e fica 5 minutos em cache.

O `/analyze-clothing` só aceita o back. Sem `VISION_API_KEY` ou `COGNITO_USER_POOL_ID` no `.env`, as rotas respondem 503: o serviço fica fechado, e não aberto. A documentação automática (`/docs`) está desligada.

## Como rodar

Pré-requisito: Python 3.12.

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows (no macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt   # no Windows, requirements-windows.txt (*)
cp .env.example .env              # e preencha
uvicorn src.api.main:app --host 0.0.0.0 --port 8000
```

(*) O `requirements-windows.txt` não traz o PyTorch nem o `transformers`: instale os dois à parte, nas versões do `requirements.txt`.

Variáveis do `.env` (explicadas no `.env.example`): `OPENAI_API_KEY`, `VISION_API_KEY` (a mesma do back) e `COGNITO_USER_POOL_ID` (o mesmo do back).

Na primeira vez, o CLIP e o U2-Net são baixados para o cache. Depois disso, suba com `HF_HUB_OFFLINE=1`, para o serviço não consultar o Hugging Face a cada início. O primeiro `/remove-background` carrega o modelo e demora alguns segundos.

## Testes

```bash
python tests/checagem_api.py      # rotas, cores das fotos de teste e segurança
python -m tests.eval.run_eval     # acerto do /analyze-clothing nas fotos rotuladas (chama a OpenAI)
```

A checagem não usa a internet: o Cognito é simulado e a OpenAI não é chamada. A avaliação está descrita em `tests/eval/README.md`; a da cor, em `src/color_detection/data/README.md`.

## Organização

```txt
src/
  api/                 rotas (main.py) e segurança (seguranca.py)
  color_detection/     cor dominante, tom e símbolo ColorADD
  clothing_analysis/   validação (CLIP), análise (OpenAI) e taxonomia das peças
  background_removal/  remoção de fundo (rembg)
  image_io.py          abre a imagem em sRGB, na orientação certa
tests/
  checagem_api.py      checagem rápida da API
  eval/                fotos rotuladas e avaliação da análise
```
