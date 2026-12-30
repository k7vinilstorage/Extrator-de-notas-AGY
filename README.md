# Extrator de notas - AGY

Extrai os dados principais de notas e cupons fiscais brasileiros (fotos de cupom NFC-e,
DANFE de NF-e, NFS-e e CF-e SAT, em imagem ou PDF) e de recibos sem valor fiscal, como os de
corrida da Uber e da 99, usando a [agy CLI](https://antigravity.google).
Roda como API HTTP em Docker ou como linha de comando.

Também lê os documentos e as informações em texto da **admissão de um funcionário** (RG, CPF,
CTPS digital, certidões, comprovantes...) e devolve uma ficha em JSON para revisão. Veja
[`/admissoes`](#post-admissoes--get-admissoesid-documentos-de-uma-admissão) e
[`docs/ADMISSAO.md`](docs/ADMISSAO.md).

Dados extraídos (do emitente):

```json
{
  "cpf_cnpj": "75.315.333/0364-80",
  "razao_social": "ATACADAO S.A.",
  "uf": "SP",
  "municipio": "SAO PAULO",
  "numero_nota": "5340",
  "data_emissao": "2026-06-06",
  "valor_total": 420.78,
  "chave_acesso": "35260675315333036480655120000053401100000056",
  "categoria_gasto": "mercado",
  "itens": null
}
```

Em DANFE de NF-e (exemplo de combustível):

```json
{
  "itens": [
    { "descricao": "DIESEL B S10", "ncm": "27101921" }
  ]
}
```

Campos que não aparecem ou estão ilegíveis vêm como `null`; recibos costumam vir sem
`chave_acesso` e `numero_nota`. `data_emissao` é só a data (`AAAA-MM-DD`), sem hora.
`chave_acesso` tem 44 dígitos (NF-e, NFC-e, CF-e SAT) ou 50 (NFS-e do padrão nacional).
`itens` traz os produtos (`descricao` e `ncm`, com 8 dígitos) de DANFE de NF-e (modelo 55); em
qualquer outro documento (NFC-e, CF-e SAT, NFS-e, recibo) vem `null`.
Categorias possíveis estão em `src/extrator_agy/schema.py`.

## Deploy com Docker

Requer Docker com Compose. O `agy` é instalado dentro da imagem.

```sh
# 1. Configuração: defina ao menos EXTRATOR_API_TOKEN
cp .env.example .env
sed -i "s/^EXTRATOR_API_TOKEN=.*/EXTRATOR_API_TOKEN=$(openssl rand -hex 32)/" .env

# 2. Build
docker compose build

# 3. Login do agy com sua conta Google (só uma vez)
docker compose run --rm -it extrator agy
#    Abra a URL mostrada no navegador, autorize, copie o código exibido e cole no terminal.
#    Depois que o agy abrir, saia com Ctrl+C. O login fica salvo no volume agy-login.

# 4. Subir a API
docker compose up -d

# 5. Conferir se o agy está logado e respondendo
TOKEN=$(grep ^EXTRATOR_API_TOKEN .env | cut -d= -f2)
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/saude/agy
```

O login sobrevive a `docker compose down`, rebuilds e restarts; só se perde com
`docker compose down -v` (que apaga o volume). Para trocar de conta, rode o passo 3 de novo e
use `/logout` dentro do agy.

Para atualizar o agy, reconstrua a imagem sem cache: `docker compose build --no-cache`.

### Imagem para terceiros

O `agy` é proprietário do Google e não pode ser redistribuído. O `compose.yaml` constrói com
`AGY=sim`, para uso no próprio servidor. A imagem que vai para outra pessoa sai de `docker build .`,
sem o argumento, e portanto sem o `agy`; quem a recebe aceita os termos do Google e roda uma vez
(e de novo para atualizar):

```sh
docker compose exec extrator instalar-agy    # baixa do Google para o volume da home
```

### Configuração (`.env`)

| Variável | Padrão | Descrição |
|---|---|---|
| `EXTRATOR_API_TOKEN` | — | Obrigatório. Token exigido em `Authorization: Bearer` |
| `EXTRATOR_PORTA` | `8000` | Porta exposta no host |
| `EXTRATOR_MODELO` | `Gemini 4 Neon (Low)` | Modelo inicial do agy (`docker compose run --rm extrator agy models`). Depois, quem manda é o `PUT /modelo` (o painel), gravado em `EXTRATOR_MODELO_ARQUIVO` |
| `EXTRATOR_MODELO_ARQUIVO` | `~/extrator-modelo.json` | Onde fica o modelo escolhido; no Docker, `/home/app`, o volume do login do agy, que sobrevive a recriar o contêiner |
| `EXTRATOR_PARALELO` | `4` | Chamadas simultâneas ao agy (para `/extrair` e `/lotes` juntos). Cada agy usa ~200 MB de RAM |
| `EXTRATOR_TIMEOUT` | `90` | Segundos por chamada ao agy |
| `EXTRATOR_REVISAR` | `1` | Reler notas que falharem na validação (`0` desliga, mais rápido) |
| `EXTRATOR_MAX_MB` | `20` | Tamanho máximo por arquivo |
| `EXTRATOR_MAX_ARQUIVOS_LOTE` | `100` | Arquivos por lote |
| `EXTRATOR_LOTE_TTL_MIN` | `60` | Minutos que um lote concluído fica disponível |
| `EXTRATOR_MAX_ARQUIVOS_ADMISSAO` | `30` | Arquivos por admissão |
| `EXTRATOR_ADMISSAO_TTL_MIN` | `30` | Minutos que uma admissão concluída fica disponível (tem dado pessoal) |
| `EXTRATOR_MAX_COMPLEMENTOS` | `5` | Complementos (arquivos e texto acrescentados depois) por admissão |
| `EXTRATOR_LIMPAR_HISTORICO` | `1` | Apaga o histórico que o agy grava de cada conversa (~1 MB por nota) |
| `EXTRATOR_FAXINA` | `1` na imagem | Faxina automática (veja [Faxina](#faxina)). Já vem ligada no Dockerfile |
| `TZ` | `America/Sao_Paulo` | Fuso horário do container |

## API

Documentação interativa em `http://localhost:8000/docs`. Todas as rotas, exceto `/saude`,
exigem `Authorization: Bearer <EXTRATOR_API_TOKEN>`. Formatos aceitos: `.jpg`, `.jpeg`,
`.png`, `.webp`, `.pdf`.

### `POST /extrair`: uma nota, resposta direta (~10–30 s)

```sh
curl -H "Authorization: Bearer $TOKEN" -F "arquivo=@cupom.jpg" http://localhost:8000/extrair
```

```json
{
  "arquivo": "cupom.jpg",
  "status": "ok",
  "nota": { "cpf_cnpj": "...", "razao_social": "...", "...": "..." },
  "problemas": [],
  "origem_chave": "QR"
}
```

`status` é `ok` ou `alerta`; em `alerta`, `problemas` lista o que não bateu na validação
(ex.: dígito verificador da chave inválido). `origem_chave` diz se a chave veio do QR code ou
da leitura da foto.

### `POST /lotes` + `GET /lotes/{id}`: várias notas em segundo plano

```sh
curl -H "Authorization: Bearer $TOKEN" -F "arquivos=@nota1.jpg" -F "arquivos=@nota2.pdf" \
     http://localhost:8000/lotes
# {"id": "3f2a...", "total": 2, "url": "/lotes/3f2a..."}

curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/lotes/3f2a...
```

```json
{
  "id": "3f2a...",
  "status": "processando",
  "criado_em": "2026-10-21T11:00:00-03:00",
  "total": 2,
  "concluidos": 1,
  "resultados": [
    { "arquivo": "nota1.jpg", "status": "ok", "nota": { "...": "..." }, "problemas": [], "origem_chave": "QR" },
    { "arquivo": "nota2.pdf", "status": "processando" }
  ]
}
```

Cada resultado passa por `pendente` → `processando` → `ok`, `alerta` ou `erro` (com o campo
`erro`). O lote fica `concluido` quando todos terminam. Os lotes ficam só em memória: somem
após `EXTRATOR_LOTE_TTL_MIN` ou num restart do container.

### `GET /limites`: quanto resta da cota do agy

```sh
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/limites
```

```json
{
  "modelo": "Gemini 4 Neon (Low)",
  "modelo_trocado": null,
  "semanal": { "restante_pct": 44.7, "renova_em": "2026-10-25T20:49:04-03:00" },
  "cinco_horas": { "restante_pct": 91.5, "renova_em": "2026-10-21T19:01:14-03:00" },
  "consultado_em": "2026-10-21T15:10:00-03:00"
}
```

É a cota do grupo de modelos Gemini, que todos dividem, com um limite semanal e um de 5 horas. Vem do `/usage` do agy, que não chama o modelo nem gasta
cota, mas leva de 3 s a mais de 1 min (o serviço de cota do Google às vezes responde 503). Por
isso a resposta sai de um cache e é atualizada em segundo plano a cada minuto em que há
consulta; `consultado_em` diz de quando é. Só a primeira chamada, ou uma depois de 15 min sem
consulta bem-sucedida, espera o agy: use um timeout de cliente de ~2 min.

### `GET /modelos` + `PUT /modelo`: qual modelo do agy usar

```sh
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/modelos
curl -X PUT -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"modelo": "Gemini 4 Carbon (Low)"}' http://localhost:8000/modelo
```

```json
{
  "atual": "Gemini 4 Neon (Low)",
  "padrao": "Gemini 4 Neon (Low)",
  "disponiveis": ["Gemini 4 Neon (High)", "Gemini 4 Neon (Low)", "..."],
  "trocado": null
}
```

`disponiveis` é a lista do `agy models` (guardada 10 min). O `PUT` só aceita um modelo dela
(400 fora da lista, 503 com o agy fora), grava em `EXTRATOR_MODELO_ARQUIVO` e vale na próxima
leitura, sem reiniciar. Prioridade: o arquivo > `EXTRATOR_MODELO` > o padrão do código.

**Modelo que some**: quando uma atualização do agy tira o modelo em uso, o agy responde
"invalid model selection" com a lista dos que existem. O serviço troca sozinho pelo Gemini mais
parecido (o mesmo nível — "Low" continua "Low" —, depois o mesmo nome noutro nível, depois o
primeiro Gemini; nunca Claude nem Orchestrator), grava a troca em `trocado`
(`{"de", "para", "em"}`) e refaz a chamada. Escolher um modelo pelo `PUT` apaga o aviso. Sem
nenhum Gemini na lista, nada é trocado e o erro diz para escolher no painel.

### `POST /admissoes` + `GET /admissoes/{id}`: documentos de uma admissão

Os documentos de **um** funcionário (imagens, PDFs e `.docx`, que entra como texto) e, no campo
`texto`, as informações que chegam escritas (cargo, salário, horário...). Carta proposta,
contrato, declaração de vale-transporte e ASO também preenchem o contrato. Cada arquivo e o texto são lidos em paralelo; a
resposta é a ficha, de onde veio cada campo e os alertas da validação. Nada é guardado em disco.

```sh
curl -H "Authorization: Bearer $TOKEN" -F "arquivos=@rg.jpg" -F "arquivos=@ctps.pdf" \
     -F "texto=Começa 10/11/2026, auxiliar administrativo, R\$ 2.500,00, 8h às 17h" \
     http://localhost:8000/admissoes
# {"id": "8c1e...", "total": 3, "url": "/admissoes/8c1e..."}

curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/admissoes/8c1e...
# {"status": "concluido", "resultado": "alerta", "documentos": [...], "ficha": {...},
#  "origens": {...}, "alertas": [...]}

curl -X DELETE -H "Authorization: Bearer $TOKEN" http://localhost:8000/admissoes/8c1e...
```

Faltou um documento ou uma informação? `POST /admissoes/{id}/complemento` (as mesmas partes)
acrescenta arquivos e texto à admissão já lida: só o que é novo vai ao agy, e a ficha é montada de
novo com tudo junto. No texto, o que o complemento cita substitui o que o texto de antes dizia.

```sh
curl -H "Authorization: Bearer $TOKEN" -F "arquivos=@comprovante.pdf" -F "texto=Casada, parda" \
     http://localhost:8000/admissoes/8c1e.../complemento
# {"id": "8c1e...", "total": 5, "complemento": 1, "url": "/admissoes/8c1e..."}
```

O que quem confere já sabe vai em `campos` (JSON `{caminho: valor}`), sem passar pelo agy: vale
acima de qualquer leitura, com a origem `informado`. Só com `campos`, a ficha volta pronta na
mesma resposta e o envio não conta no limite de complementos.

```sh
curl -H "Authorization: Bearer $TOKEN" -F 'campos={"funcionario.estado_civil": "casado"}' \
     http://localhost:8000/admissoes/8c1e.../complemento
```

Quando dois documentos discordam (nome diferente no RG e na CTPS, por exemplo), o campo vem
`null` e o alerta traz os candidatos: quem revisa decide. Apague a admissão com `DELETE` assim
que guardar a ficha; senão ela some em `EXTRATOR_ADMISSAO_TTL_MIN`. `POST /admissao` faz o mesmo
e espera o resultado (de 30 s a alguns minutos). Detalhes, campos e alertas em
[`docs/ADMISSAO.md`](docs/ADMISSAO.md).

### `POST /contratos/leituras` e `POST /contratos/redacoes`: contratos societários

O painel E1V monta com estas rotas o contrato social de abertura, a alteração contratual, a
transformação e o distrato. **Aqui não fica nada guardado**: o painel guarda os documentos, a
ficha e as versões, e cada pedido traz tudo o que precisa. O resultado some depois de
`EXTRATOR_CONTRATO_TTL_MIN` (30) ou com o `DELETE`.

- `POST /contratos/leituras` (multipart) recebe `arquivos` (fotos, PDF ou .docx, até
  `EXTRATOR_MAX_ARQUIVOS_CONTRATO`), `texto` e `contexto` (JSON com `tipo_ato`, `catalogo` e
  `ficha_atual`). O `tipo_ato` é `abertura`, `alteracao`, `transformacao` ou `distrato`, cada
  item do `catalogo` traz `id`, `nome`, `tipo`, `natureza` e `quando_usar`, e `ficha_atual`
  carrega os campos que o operador digitou.
  - Cada arquivo é lido por conta própria. Um .docx vira texto sem passar pelo agy, e um PDF
    com texto guarda o texto dele.
  - Uma última chamada junta tudo e devolve `ficha`, `alertas` e `modelos` (até 3 ids do
    catálogo, com o motivo). Vêm também `leituras` (sem os textos) e `textos` (a íntegra dos
    atos registrados e dos .docx).
- `POST /contratos/redacoes` (JSON) recebe `tipo_ato`, `modelo`, `ajuste`, `ficha`, `textos`,
  `pedido` e `historico`. O `modelo` são os blocos numerados de partida
  (`{i, tipo: paragrafo|tabela, texto|linhas}`): o modelo do escritório na primeira versão, ou
  a versão atual num ajuste, que vem com `ajuste: true` para só o pedido mudar.
  - Devolve os `blocos` do contrato. Cada um traz `origem`, que é o `i` do bloco de partida de
    onde veio: é por ele que o painel copia a formatação do Word. Origem fora da partida vira
    `null`.
  - Vêm também `resumo` (o que mudou) e `pendencias` (o que ficou como `[PENDENTE: …]`).
  - Formatação, só quando o pedido manda (0.14.0): `alinhamento` no bloco (`justificado`,
    `centro`, `esquerda`, `direita`) e `formatacao` (`{fonte, tamanho}` em pontos, de 6 a 36)
    para o documento todo. Valor fora disso sai. O painel aplica no Word; o resto da formatação é
    a do modelo.
- `GET` e `DELETE` em `/contratos/leituras/{id}` e `/contratos/redacoes/{id}`. O `GET` devolve
  `status` (`processando`, `concluido` ou `erro`), `total`, `concluidos`, `resultado` e `erro`.

### Erros

| Código | Quando |
|---|---|
| 400 | Admissão sem arquivo nem texto, ou `tipos` inválido |
| 401 | Token ausente ou errado |
| 404 | Lote ou admissão não encontrado (ou expirado) |
| 409 | Complemento de uma admissão que ainda está sendo lida, que terminou com erro, ou além de `EXTRATOR_MAX_COMPLEMENTOS` |
| 413 | Arquivo grande demais, arquivos demais no lote ou na admissão, ou texto longo demais |
| 415 | Formato não suportado |
| 422 | PDF ilegível ou protegido por senha |
| 502 | O agy falhou duas vezes seguidas nessa nota, ou não conseguiu consultar a cota |
| 503 | O agy está sem login (rode o passo 3 do deploy); numa admissão assíncrona, vira `status: erro` |
| 504 | A consulta da cota não terminou a tempo |

## Linha de comando

Requer o `agy` instalado e autenticado na máquina, e o [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run extrator notas/                  # processa a pasta notas/ e grava em saida/
uv run extrator notas/ -o resultados/   # outra pasta de saída
uv run extrator foto1.jpg foto2.pdf     # arquivos avulsos
uv run extrator notas/ -r -j 8          # inclui subpastas e processa 8 por vez
uv run extrator notas/ --forcar         # reprocessa o que já tem JSON
uv run extrator notas/ --sem-revisao    # não relê notas que falharem na validação
uv run extrator notas/ -m "Gemini 4 Argon (Medium)"   # modelo mais forte para fotos ruins
```

Grava `saida/<arquivo>.json`, um por nota. Notas que já têm JSON no formato atual são puladas.

## Como funciona

1. **PDF** (`pdf.py`): cada página vira um PNG (em PDFs com mais de 4, só as duas primeiras e
   as duas últimas). O texto do PDF, quando existe, é lido para conferir o NCM.
   O agente não lê PDF direto: tenta rodar `pdftotext`, `python` etc., e o agy em modo não
   interativo nega comandos e termina sem resposta. Imagem ele abre com `read_file`.
2. **QR code** (`qr.py`): tenta ler o QR do cupom (na foto ou nas páginas do PDF) localmente.
   Quando consegue, a chave de acesso vem exata dele, sem depender da leitura dos dígitos
   impressos. Na NFS-e o QR é uma URL do portal nacional com a chave de 50 dígitos.
3. **agy** (`agy.py`): as imagens são copiadas para um diretório temporário, que vira o único
   workspace do agente, rodando em modo não interativo (`--print`) com `--json-schema` para
   fixar o formato da resposta. No Docker, sem regras de permissão, o agy nega comandos e o
   agente só consegue ler arquivos. Fora dele vale o `toolPermission` da sua configuração do agy
   (com `always-proceed`, comandos rodam sem perguntar). Chamadas que falham, passam do timeout
   ou terminam sem resposta são repetidas uma vez.
4. **Validação** (`validacao.py`): deixa a data em `AAAA-MM-DD`, confere o dígito
   verificador do CPF/CNPJ e da chave, e se UF, ano/mês, CPF/CNPJ e número embutidos na chave
   batem com o que foi lido. Vale para a chave de 44 posições e para a de 50 da NFS-e nacional
   (município IBGE, ambiente, tipo de inscrição, CPF/CNPJ, número com 13 dígitos, ano/mês,
   código e DV, módulo 11 como na NF-e). Em NF-e, confere se há itens, se cada NCM tem 8 dígitos
   e, quando o PDF tem camada de texto, se o NCM está impresso nele. Se algo falhar, a nota é lida
   de novo uma vez, informando ao modelo os problemas encontrados.

O fluxo fica em `extracao.py`, compartilhado pela API (`api.py`) e pela CLI (`cli.py`).

### Faxina

A cada chamada o agy deixa restos que ele mesmo não apaga: um log (~30 KB), uma linha em
`conversation_summaries.db`, um arquivo em `implicit/` e uma entrada em
`cache/last_conversations.json` (que ele relê e regrava inteiro a cada chamada). Quando o agy é
morto antes de responder, sobra também a conversa inteira (~1 MB). E um restart no meio de um
lote deixa os uploads no `/tmp`.

A API faz uma faxina (`faxina.py`) ao ligar e a cada pedido novo, no máximo uma vez a cada
10 min, em segundo plano. Apaga:

- conversas do agy com mais de 1 hora, e o que sobrou delas nos arquivos acima;
- logs do agy com mais de 7 dias;
- pastas do extrator no `/tmp` com mais de 2 horas que não sejam de um lote ainda na fila.

Os dados do agy só são tocados com `EXTRATOR_LIMPAR_HISTORICO=1`. A faxina vem ligada apenas na
imagem Docker (`EXTRATOR_FAXINA=1`): rodando a API fora dela, apagaria o histórico do seu agy
pessoal.

## Testes

```sh
uv run pytest
```

O repositório é público: testes e exemplos usam só dados fictícios. Uma chave de acesso real
permite consultar a nota na SEFAZ, com o destinatário, então nunca entra no repositório nem em
nome de arquivo citado nos testes. Os testes que leem notas reais procuram os arquivos em
`notas/` (fora do git) e são pulados quando ela não existe.
