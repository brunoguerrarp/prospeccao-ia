# Prospecção IA

Ferramenta de prospecção B2B para quem vende para a indústria no Brasil: descobre empresas por CNAE e cidade, enriquece o cadastro, acha
site e contatos (com prioridade para Compras), pesquisa o site com IA, decide se vale prospectar e escreve o
primeiro contato por e-mail, ligação, WhatsApp ou LinkedIn. Tudo passa por um CRM local, e **nada é enviado sem
revisão humana**.

```
Casa dos Dados ──► Receita (minhareceita / BrasilAPI) ──► site + contatos ──► IA (OpenRouter) ──► CRM
  descobrir            enriquecer                          contatos          pesquisar/escrever    revisar e enviar
```

## O que faz

| Etapa | O que acontece | Custo |
|---|---|---|
| Descobrir | Busca empresas ativas por CNAE, nicho, cidade e UF | grátis |
| Enriquecer | Capital, porte, situação; descarta pequenas, inativas e da lista "excluir" | grátis |
| Contatos | Acha o site e lê páginas de contato, compras e "seja fornecedor"; extrai e-mails, telefones e WhatsApp | ~US$ 0,005 por busca web |
| Pesquisar | A IA lê o site, avalia aderência e decide prospectar / revisar / descartar | centavos por empresa |
| Escrever | Rascunho de e-mail verificado por regras (sem promessas, sem jargão, opt-out e assinatura) | incluso |
| Próximo passo | Sugere o canal por regras e gera modelo de e-mail, roteiro de ligação, WhatsApp ou LinkedIn | centavos |
| Medir | Registra o que foi feito e quem respondeu; taxa de resposta por canal no painel | — |

## Começar (Windows)

Requisito: [Docker Desktop](https://www.docker.com/products/docker-desktop/) e uma chave do [OpenRouter](https://openrouter.ai).

1. Clone ou baixe este repositório.
2. Copie `.env.example` para `.env` e preencha `EMPRESA_NOME`, `REMETENTE_NOME`, `LLM_API_KEY` e `POSTGRES_PASSWORD`.
3. Dê dois cliques em `iniciar_crm.bat`. Na primeira vez ele constrói a imagem (alguns minutos) e abre o CRM em
   `http://127.0.0.1:8000`.
4. Na primeira execução são criados `contexto_empresa.md`, `frentes_ia.md` e `config_prospeccao.json` a partir dos
   modelos `.example`. **Edite os três com os dados reais da sua empresa antes de prospectar.**
5. Opcional: coloque sua logo em `marca/logo.png`.

Em Linux/macOS: `cp .env.example .env`, edite, e `docker compose up -d --build`.

## Arquivos que você edita (não vão para o Git)

| Arquivo | O que define |
|---|---|
| `.env` | Nome da empresa e de quem assina, chave do OpenRouter, senha do banco, agenda do robô |
| `contexto_empresa.md` | Quem é a empresa, o que entrega, provas, processos por nicho, opt-out e assinatura |
| `frentes_ia.md` | Ofertas de IA por área do destinatário e como falar delas |
| `config_prospeccao.json` | UF, capital mínimo, nichos e CNAEs, cidades, CNPJs a excluir, termos proibidos |
| `marca/logo.png` | Logo no CRM (opcional) |

## Estrutura

```
crm.py                 CRM web (FastAPI + HTMX): painel, executar, empresas, ficha, fila de revisão
pipeline.py            Linha de comando: descobrir, enriquecer, contatos, processar, pesquisar, tudo, status
descoberta.py          Casa dos Dados, Receita, filtros de CNAE/cidade
contatos.py            Site oficial e contatos (anti-invenção: só grava o que aparece numa página aberta)
agente_prospeccao.py   Prompt, verificação do e-mail, chamada à IA, conexão com o banco
abordagem.py           Próximo passo sugerido e modelos por canal
agendador.py           Rodadas automáticas (container "agendador")
revisao.py, lote.py    Revisão e lote pelo terminal (alternativas ao CRM)
templates/, static/    Telas do CRM
db/init/               Esquema do banco (Postgres 17 + pgvector)
*.bat                  Iniciar, parar, logs, backup, restaurar, rodada manual
docs/OPERACAO.md       Manual de operação detalhado
tests/                 Testes sem rede e sem banco
```

## Regras que o sistema impõe

- **Revisão humana sempre**: e-mails vão para a fila; WhatsApp e LinkedIn abrem com o texto pronto para você enviar.
- **LGPD**: todo contato guarda a origem (página onde foi publicado); opt-out em toda mensagem e por contato.
- **Sem WhatsApp frio em massa** e sem raspagem de LinkedIn.
- **Sem invenção**: contato citado pela busca na web só é gravado se aparecer numa página que o sistema abriu;
  o e-mail é reprovado se prometer resultado, economia ou desfecho jurídico.

## Testes

```
pip install -r requirements.txt pytest
pytest tests
```

## Mudar de máquina

`backup_banco.bat` → copie a pasta (com `.env` e `backup\`) → `iniciar_crm.bat` na nova → `restaurar_banco.bat`.
Detalhes em [docs/OPERACAO.md](docs/OPERACAO.md).

## Limitações conhecidas

- A busca gratuita da Casa dos Dados entrega até 20 empresas por consulta; o sistema tenta paginar e avisa quando não consegue.
- O endpoint da Casa dos Dados não é documentado e pode mudar sem aviso.
- Os prompts assumem venda B2B para a indústria (equipamentos, automação e IA aplicada). Para outro mercado, revise
  as regras em `agente_prospeccao.py` e `abordagem.py` além dos arquivos de contexto.
- Pensado para o Brasil: CNAE, Receita Federal, LGPD e textos em português.

## Licença e autoria

[MIT](LICENSE). Desenvolvido por Bruno Guerra.
