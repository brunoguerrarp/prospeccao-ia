# Manual de operação

Postgres + pgvector (CRM de leads e base do RAG) e, opcionalmente, Ollama para testes com modelo local.

## Docker: tudo em containers (e como mudar de máquina)

Banco, CRM e agendador rodam no Docker. No PC só é preciso o **Docker Desktop**; Python não é mais necessário.

| Arquivo | Para quê |
|---|---|
| `iniciar_crm.bat` | Abre o Docker se precisar, sobe tudo e abre o CRM no navegador |
| `parar.bat` | Para os containers (os dados ficam guardados) |
| `ver_logs.bat` | Mostra o que o CRM e o agendador estão fazendo |
| `backup_banco.bat` | Salva o banco em `backup\banco_AAAAMMDD_HHMM.dump` |
| `restaurar_banco.bat` | Substitui o banco pelo backup mais recente (ou por um arquivo indicado) |
| `rodar_pipeline.bat` | Roda uma rodada do pipeline agora |

- O código, o `.env`, `contexto_empresa.md`, `config_prospeccao.json`, `frentes_ia.md` e `saida\` ficam na pasta do
  projeto, montada dentro do container: atualizar arquivos continua sendo extrair o zip por cima.
  Só é preciso reconstruir (o `iniciar_crm.bat` já faz isso) quando mudar o `requirements.txt`.
- O banco fica num volume do Docker, **fora da pasta**. Para levar a outra máquina, use o backup.
- O agendador roda dentro do Docker; configure horário e dias no `.env` (`AGENDA_*`). Ele e o CRM não rodam
  dois lotes ao mesmo tempo (trava em `saida\pipeline.lock`).
- Para tudo subir sozinho ao ligar o PC: Docker Desktop → Settings → General → "Start Docker Desktop when you sign in".

### Mudar de máquina
1. Na máquina antiga: `backup_banco.bat`.
2. Copie a pasta inteira do projeto (com `.env` e `backup\`) para a nova máquina. O `.env` tem sua chave e senha:
   use pendrive ou pasta pessoal, nunca e-mail ou grupo.
3. Na nova: instale o Docker Desktop, abra-o uma vez e rode `iniciar_crm.bat` (a primeira vez baixa as imagens).
4. Rode `restaurar_banco.bat` e confirme.

## Pré-requisitos (Windows 11)
1. Virtualização (VT-x) ativada na BIOS.
2. WSL2: `wsl --install` no PowerShell como administrador.
3. Docker Desktop instalado, usando o backend WSL2.
4. Limite de memória do WSL: copie `docs\wslconfig.example` para `C:\Users\<seu-usuario>\.wslconfig` e rode `wsl --shutdown`.

## Subir
```powershell
copy .env.example .env      # edite a senha
docker compose up -d
docker compose ps           # db deve aparecer como healthy
```

Com LLM local (opcional, pesado em máquinas modestas):
```powershell
docker compose --profile local-llm up -d
docker compose exec ollama ollama pull qwen3.5:2b
```

## Conectar ao banco
Host `localhost`, porta `5432`, usuário/senha/banco do `.env` (DBeaver, pgAdmin ou `psql`).

## Agente de prospecção (Python)
Com Docker (padrão), não instale nada: rode qualquer comando deste manual dentro do container, por exemplo
`docker compose exec app python pipeline.py status`. O Python no PC só é necessário se quiser rodar fora do Docker:
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1      # se bloquear: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt
```
No `.env`, preencha `LLM_API_KEY` com a chave do OpenRouter.

Teste sem gravar no banco:
```powershell
python agente_prospeccao.py --empresa "Nome da Empresa" --site site.com.br --nicho "Autopeças" --cidade "Gravataí/RS" --sem-banco
```

Com contato (grava empresa, contato e rascunho no banco; `--origem` é obrigatório pela LGPD):
```powershell
python agente_prospeccao.py --empresa "Nome" --site site.com.br --nicho "Autopeças" `
  --contato-nome "Fulano" --contato-cargo "Coordenador de SST" --contato-email "fulano@empresa.com" `
  --origem "Perfil público no LinkedIn, consultado em 01/12/2026"
```

Cada execução gera um arquivo em `saida\` com resumo, sinais, ganchos e o rascunho. Nada é enviado automaticamente.
O posicionamento, a linha de opt-out e a assinatura ficam em `contexto_empresa.md`.

Ver rascunhos no banco:
```powershell
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT e.nome, m.assunto, m.status FROM mensagens m JOIN contatos c ON c.id=m.contato_id JOIN empresas e ON e.id=c.empresa_id;"'
```

## CRM visual (recomendado para o dia a dia)

Dê dois cliques em `iniciar_crm.bat`. O navegador abre em http://127.0.0.1:8000. O CRM roda no Docker em segundo
plano (pare com `parar.bat`). Só a sua máquina acessa.

- **Painel:** funil, números do dia, nichos e últimas decisões.
- **Fila de revisão:** aprovar, editar, descartar, trocar o destinatário (a saudação se ajusta) e
  "Reescrever com IA" com um pedido seu ("mais curto", "foque em inspeção"). A verificação das regras
  aparece em cada rascunho. Aprovados: baixe o .zip de .eml, envie pelo Outlook e marque como enviados.
- **Empresas:** filtros por nicho, etapa, decisão e prioridade; ficha com cadastro, site, análise da IA,
  contatos (adicionar decisor, opt-out) e mensagens. "Pesquisar agora" roda a pesquisa só daquela empresa;
  se o site estiver errado, corrija na ficha antes.
- **Executar:** Descobrir, Enriquecer, Pesquisar e Status com o registro ao vivo na tela.

## Fluxo automático (descoberta → decisão → rascunho → sua aprovação)

O banco é atualizado automaticamente (db\migrations) sempre que o pipeline roda.

### Configuração
`config_prospeccao.json`: CNAEs por nicho, cidades, capital mínimo, limites de aderência e lista `excluir`
(nomes ou CNPJs que nunca devem ser abordados, por exemplo clientes atuais e de parceiros)
e `termos_proibidos` (expressões que reprovam o rascunho, com o motivo).

### Comandos
```powershell
python pipeline.py descobrir --debug     # 1ª vez: busca empresas e salva a resposta bruta em saida\debug_casadosdados.json
python pipeline.py enriquecer --limite 300 # só cadastro (grátis, sem IA): descarta as pequenas
python pipeline.py processar --limite 3  # pesquisa as maiores qualificadas: site, e-mail, decisão e rascunho
python pipeline.py descobrir --cnae 2539001 --cidade "Caxias do Sul,Farroupilha" --rotulo Usinagem
python pipeline.py descobrir --nicho Fundição --uf SC --cidade Joinville
python pipeline.py contatos --limite 20  # acha site, telefones, WhatsApp e e-mails de quem está sem (Compras primeiro)
python pipeline.py contatos --id 140     # só uma empresa
python pipeline.py status                # funil: quantas em cada etapa/decisão
python revisao.py                        # sua fila: [a]provar [e]ditar [d]escartar
python revisao.py --exportar             # .eml dos aprovados em saida\envio (duplo clique abre no Outlook)
python revisao.py --enviados             # depois de enviar, marca como enviados
```
`--sem-web` no pipeline desliga a busca paga de sites (só tenta pelo domínio).

### Rodar sozinho (agendador)
O container `<PROJETO>-agendador` roda o pipeline nos horários do `.env`:
```
AGENDA_ATIVA=1
AGENDA_HORARIOS=02:00            # um ou mais: 02:00,13:00
AGENDA_DIAS=todos                # ou seg,ter,qua,qui,sex
AGENDA_COMANDO=tudo --limite 10
```
O PC precisa estar ligado e o Docker Desktop aberto nesse horário. O log fica em `saida\pipeline.log`.
Não use também o Agendador de Tarefas do Windows: rodaria em dobro.

### Como ele decide
1. Cadastro (Receita): descarta se inativa, porte pequeno (capital abaixo do mínimo e porte não "DEMAIS") ou na lista `excluir`.
2. Site: tenta o domínio do e-mail da Receita (se não for de contador/genérico), depois palpites pelo nome
   (soares.com.br, metalurgicasoares.com.br, .ind.br, .com), depois busca na web (OpenRouter, ~US$ 0,005 por busca + tokens).
   Aceita a página se citar o nome; "confirmado" só se também citar a cidade ou o CNPJ. Sem confirmação, a decisão vira "revisar".
   Diretórios de CNPJ, LinkedIn, Facebook e Instagram nunca são aceitos como site oficial.
3. Contatos: lê a home e até 5 páginas de contato, compras, suprimentos e "seja fornecedor". Extrai e-mails (inclusive os
   escondidos pelo Cloudflare), telefones, 0800 e WhatsApp publicados. Ordem do e-mail: compras@/suprimentos@ →
   comercial@/vendas@ → contato@ → engenharia@; ignora rh@, nfe@, financeiro@, lgpd@.
   Telefone ou e-mail que a busca na web citar só é gravado se aparecer numa página que o sistema abriu (contra invenção).
   Com e-mail de Compras, o rascunho vai para Compras / Suprimentos e fala de cadastro de fornecedor.
4. Pesquisa do site pelo agente: descarta se não houver fabricação própria ou se a aderência for baixa;
   "revisar" para casos incertos; "prospectar" com prioridade A (capital alto ou aderência 80+) ou B.
5. Nada é enviado sem você aprovar.

## Observações
- Marca no CRM: `EMPRESA_NOME` no `.env` e sua logo em `marca\logo.png` (fora do Git).
- As portas ficam presas a 127.0.0.1: nada fica exposto na rede.
- O esquema em `db/init` só roda na primeira subida. Para recriar do zero: `docker compose down -v` (apaga os dados).
- O embedding está fixado em 1024 dimensões (bge-m3 / Qwen3-Embedding-0.6B). Trocou de modelo, ajuste `vector(1024)`.
