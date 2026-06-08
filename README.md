# Sistema de Envio Automático de Currículos — LinkedIn

Ferramenta pessoal para candidatar-se automaticamente a vagas de **Cientista de Dados Sênior** no LinkedIn via "Candidatura Simplificada" (Easy Apply).

## ⚠️ AVISO IMPORTANTE — Termos de Uso do LinkedIn

O LinkedIn **proíbe automação e bots** em seu Contrato de Usuário. O uso desta ferramenta pode resultar em **restrição ou banimento da sua conta**. Esta ferramenta é fornecida para uso pessoal e educacional. O usuário assume todos os riscos.

Para mitigar o risco, a ferramenta:
- Usa navegador **visível** (você vê tudo acontecendo)
- Adiciona **atrasos aleatórios** entre ações para imitar comportamento humano
- Opera em modo **semi-automático** — você sempre confirma antes de enviar
- Respeita um **limite diário** configurável de candidaturas

## Requisitos

- Python 3.10+
- Conta no LinkedIn

## Instalação

```bash
pip install -r requirements.txt
playwright install chromium
```

## Configuração

1. Copie seu currículo para `data/curriculo.pdf`
2. Edite `config/perfil.yaml` com seus dados pessoais
3. Edite `config/respostas.yaml` com suas respostas padrão de triagem
4. Ajuste `config/config.yaml` conforme necessário (localização, limites, etc.)

## Uso

```bash
# Modo dry-run (preenche mas não envia — para testar)
python src/main.py --dry-run

# Modo normal (semi-automático — você confirma antes de enviar)
python src/main.py

# Limitar a N candidaturas na sessão
python src/main.py --max 5

# Usar palavras-chave específicas
python src/main.py --keywords "Senior Data Scientist"
```

## Estrutura

```
config/
  config.yaml      # filtros de busca, limites, comportamento
  perfil.yaml      # seus dados pessoais
  respostas.yaml   # respostas de triagem (cresce automaticamente)
data/
  curriculo.pdf    # seu currículo (você fornece)
  aplicadas.db     # histórico de candidaturas (SQLite, gerado automaticamente)
logs/              # logs de execução (gerado automaticamente)
session/           # sessão do navegador (gerado automaticamente, não commitar)
src/               # código-fonte
```

## Como funciona

1. Na primeira execução, abre o LinkedIn para você **logar manualmente** (resolve captcha/2FA)
2. Busca vagas com filtro de Candidatura Simplificada
3. Para cada vaga nova, preenche o formulário automaticamente
4. Ao chegar no botão "Enviar", **pausa e aguarda sua confirmação**
5. Registra todas as candidaturas no banco para evitar duplicatas
6. Quando aparecer uma pergunta nova/desconhecida, **pergunta você no terminal** e salva a resposta
