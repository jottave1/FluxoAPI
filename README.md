<div align="center">

<img src="static/icon.svg" width="72" alt="FluxoAPI">

# FluxoAPI

**Boas conexões seguem um fluxo.**

Confirmação de contas e automação de e-mails com fila persistente e painel de acompanhamento.

![Python](https://img.shields.io/badge/Python-3.13-ad512e?style=flat-square)
![FastAPI](https://img.shields.io/badge/API-FastAPI-ad512e?style=flat-square)
![SQLite](https://img.shields.io/badge/Database-SQLite-ad512e?style=flat-square)
[![CI](https://github.com/jottave1/FluxoAPI/actions/workflows/ci.yml/badge.svg)](https://github.com/jottave1/FluxoAPI/actions)
[![MIT](https://img.shields.io/badge/Licença-MIT-ad512e?style=flat-square)](LICENSE)

[Executar](#executar) · [Testes](#testes) · [Configuração](#configuração)

<img src="docs/images/inicio.png" width="100%" alt="Interface inicial do FluxoAPI">

</div>

## Sobre

Uma implementação nova, com código, API e interface escritos para este projeto. Python cuida dos dados e das regras; HTML, CSS e JavaScript compõem a experiência web, sem Node ou build obrigatórios para executar.

<img src="docs/images/painel.png" width="100%" alt="Painel funcional do FluxoAPI">

## Executar

Requisito: **Python 3.13**. Na pasta do projeto:

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python server.py
```

No Linux/macOS, use `.venv/bin/python` nos dois últimos comandos.

Abra **http://localhost:8106**. O banco local é criado automaticamente em `data/`. A documentação da API fica em **http://localhost:8106/docs** e o schema em `/openapi.json`.

Com Docker:

```bash
docker compose up --build
```

O Compose usa um volume persistente e expõe a porta apenas na interface local do computador. Para configurar credenciais no container, passe variáveis no Compose ou um `env_file`; o `.env` não é copiado para a imagem.

## O que você pode fazer

- Criar uma conta inicialmente inativa.
- Colocar o código de confirmação na fila de e-mail sem esperar o SMTP.
- Confirmar a conta com código temporário e receber access e refresh tokens.
- Gerar automaticamente o e-mail de boas-vindas após a confirmação.
- Reenviar o código e acompanhar a jornada da conta.
- Criar modelos com a variável `{{nome}}` e dispará-los para a própria conta confirmada.
- Consultar mensagens pendentes, aceitas pelo SMTP e tentativas esgotadas.
- Editar o próprio nome, renovar ou encerrar a sessão e excluir a conta.

<img src="docs/images/fila.png" width="100%" alt="Caixa de saída com mensagens de confirmação, boas-vindas e modelos">

## Experimente o fluxo completo

1. Clique em **Experimentar o fluxo completo** para cadastrar um usuário fictício local.
2. Abra o e-mail de teste e confirme o código de seis dígitos.
3. A conta é ativada e a mensagem de boas-vindas é colocada na fila.
4. Abra **Automações**, crie um modelo e clique em **Disparar para mim**.
5. Consulte **Caixa de saída** para ler a mensagem e conferir seu estado.

Sem SMTP configurado, as mensagens ficam pendentes e podem ser lidas pela própria conta. “Aceita pelo SMTP” indica que o servidor de e-mail aceitou a mensagem; não comprova que o destinatário leu ou recebeu na caixa principal.

## Regras e processamento

O cadastro cria um usuário inativo e um código com validade de dez minutos. O código da pendência é armazenado como hash e bloqueia após cinco erros. A verificação ativa a conta e adiciona o e-mail de boas-vindas na mesma transação. Senhas usam Argon2; tokens são emitidos pela biblioteca PyJWT.

Os e-mails ficam em uma tabela persistente e um worker local os processa em segundo plano. A resposta HTTP não espera a entrega. O worker tenta até cinco vezes e registra o estado no banco. A fila desta versão não é Celery/Redis: é uma implementação local de outbox, voltada a executar a demonstração com poucos requisitos. Execute um processo de aplicação para evitar concorrência entre workers de envio.

Os modelos desta versão disparam para a **própria conta verificada**, sem permitir envio arbitrário para terceiros. O e-mail de boas-vindas é o gatilho automático pronto; novos gatilhos de negócio podem usar a mesma função `queue_mail` no código.

## API

| Método | Rota | Finalidade |
| --- | --- | --- |
| POST | `/api/register` | Criar conta inativa e enfileirar código |
| POST | `/api/resend` | Substituir o código e enfileirar novo aviso |
| POST | `/api/verify` | Ativar a conta e gerar boas-vindas |
| POST | `/api/login`, `/api/refresh`, `/api/logout` | Gerenciar os tokens da sessão |
| GET / PATCH / DELETE | `/api/me` | Consultar, editar nome ou excluir a própria conta |
| GET | `/api/activity` | Histórico vinculado ao usuário |
| GET | `/api/outbox` | Consultar somente os próprios e-mails |
| GET / POST | `/api/templates` | Consultar e criar modelos próprios |
| POST | `/api/templates/{id}/send` | Disparar modelo para a própria conta |

Nas rotas protegidas, use `Authorization: Bearer SEU_ACCESS_TOKEN`. O access expira em 15 minutos; o refresh rotativo tem validade de até sete dias e o anterior é invalidado a cada uso.

## Escopo

Reconstrução com API, modelo de dados e interface próprios. Os fluxos de confirmação e automação funcionam com persistência local; a arquitetura é diferente da implementação Django/Celery/Redis. Não foi testada entrega real de SMTP nesta instalação. A demonstração não representa um serviço de disparos em massa, campanhas ou monitoramento de abertura.

## Configuração

Copie `.env.example` para `.env`. Variáveis do sistema têm prioridade.

| Variável | Uso |
| --- | --- |
| `HOST`, `PORT` | Interface e porta do servidor |
| `PUBLIC_URL` | Origem aceita para escritas do navegador |
| `DATABASE_PATH` | Caminho do banco local |
| `DEMO_MODE` | `1` habilita demonstração; `0` desativa |
| `COOKIE_SECURE` | `1` para cookies de sessão sob HTTPS |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_TLS` | Transporte de e-mail |
| `SMTP_FROM`, `SMTP_USER`, `SMTP_PASSWORD` | Remetente e autenticação SMTP |

Sem SMTP, os e-mails permanecem na fila local. Configurar um provedor exige as credenciais do responsável pela instalação. Os testes não enviam e-mails reais. O worker local verifica a fila a cada dez segundos.

Para exposição pública, use HTTPS, uma origem explícita em `PUBLIC_URL`, `DEMO_MODE=0`, um banco novo sem contas fictícias e backup. Desativar o modo demo não apaga dados já existentes. Os projetos usam um único processo de aplicação e não têm infraestrutura distribuída.

## Estrutura

```text
server.py           Entrada da API e regras do produto
core.py             Persistência, sessões e fila de e-mails
platform_app.py     Inicialização e infraestrutura HTTP
static/             Interface e interações do navegador
test_api.py         Testes com banco temporário
docs/images/        Capturas da implementação nova
```

`identity.py` concentra o cadastro pendente/inativo, confirmação, tokens, perfil e modelos.

## Testes

```bash
python -m unittest -v
```

As suítes usam um banco temporário e cobrem os fluxos e falhas relevantes do produto. O workflow no GitHub também compila o Python e verifica a sintaxe do JavaScript, com execução automática em pushes e pull requests e acionamento manual por **Run workflow**.

A interface foi exercitada em Chrome com larguras de 1440 e 390 px. As capturas mostram dados fictícios usados na verificação local; não são números de clientes reais.

<details><summary>Interface no celular</summary>

<img src="docs/images/mobile.png" width="340" alt="Interface responsiva no celular">

</details>

## Licença

[MIT](LICENSE).
