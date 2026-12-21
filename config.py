"""Configuração do Clip Digital.

Lê CHAVE_SERVIDOR, MODELO_SERVIDOR, SERVIDOR_IA_BASE, UPDATE_BASE_URL,
SERVIDOR_LICENCAS_URL e CHAVE_LICENCA das variáveis de ambiente.
Se existir um arquivo .env na pasta do projeto, ele é carregado
(sem python-dotenv) e SEM sobrescrever variáveis já exportadas.
Nenhuma chave real fica no código.

Dois modos de uso no computador do cliente:
  - Modo licença: SERVIDOR_LICENCAS_URL preenchido. O cliente entra com um
    código de licença e as consultas passam pelo servidor de licenças do Biruim,
    que guarda a chave da Clip Digital. Não precisa de CHAVE_SERVIDOR neste computador.
  - Modo direto: SERVIDOR_LICENCAS_URL vazio. Usa a CHAVE_SERVIDOR deste computador.
"""

import hashlib
import os
import platform
import re
import socket
import uuid
from pathlib import Path

PASTA_PROJETO = Path(__file__).resolve().parent
ARQUIVO_ENV = PASTA_PROJETO / ".env"
ARQUIVO_MACHINE_ID = PASTA_PROJETO / ".machine_id"

MODELO_PADRAO = "clip-digital"
BASE_PADRAO = ""
PLACEHOLDERS = {"", "cole_sua_chave_aqui", "sua_chave_aqui", "changeme", "sua_chave_real"}
PLACEHOLDERS_LICENCA = {"", "cole_seu_codigo_de_licenca_aqui", "cont-xxxx-xxxx-xxxx"}
# Endereço padrão do manifesto de atualizações diárias (repositório público Clip Digital).
URL_ATUALIZACAO_PADRAO = "https://raw.githubusercontent.com/biruim/clip-digital/main/manifesto.json"
# Servidor de licenças Clip Digital na nuvem. Usado quando SERVIDOR_LICENCAS_URL não foi
# definido e este computador não tem chave local própria (instalação limpa do cliente).
# Para desligar o modo licença, defina SERVIDOR_LICENCAS_URL=direto no .env.
URL_LICENCAS_PADRAO = "https://clip-digital.apps.grok.bot"
VALORES_MODO_DIRETO = {"direto", "local", "nenhum", "off", "desligado", "0", "nao", "não"}


def carregar_env(caminho: Path = ARQUIVO_ENV) -> None:
    """Carrega um .env simples (CHAVE=valor), sem sobrescrever variáveis já definidas."""
    if not caminho.is_file():
        return
    for linha in caminho.read_text(encoding="utf-8-sig").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        if linha.startswith("export "):
            linha = linha[len("export "):].strip()
        chave, _, valor = linha.partition("=")
        chave = chave.strip()
        valor = valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in ("'", '"'):
            valor = valor[1:-1]
        elif " #" in valor:
            valor = valor.split(" #", 1)[0].strip()
        if chave and chave not in os.environ:
            os.environ[chave] = valor


class ConfiguracaoError(RuntimeError):
    """Erro de configuração com mensagem amigável em português."""


def chave_configurada(chave: str) -> bool:
    return chave.strip().lower() not in PLACEHOLDERS


def eh_ollama_local(base: str) -> bool:
    """True se o endereco aponta para um Ollama local (modo de teste gratuito)."""
    b = (base or "").strip().lower()
    return (":11434" in b) or "ollama" in b


def licenca_configurada(chave: str) -> bool:
    return chave.strip().lower() not in PLACEHOLDERS_LICENCA


def obter_configuracao(exigir_chave: bool = True) -> dict:
    """Devolve dict com api_key, modelo, base, update_base_url, chave_ok,
    servidor_licencas_url, chave_licenca e modo_licenca.

    Se exigir_chave=True e a chave estiver ausente ou com o placeholder,
    lança ConfiguracaoError com uma mensagem clara em português.
    No modo licença a CHAVE_SERVIDOR não é exigida neste computador.
    """
    carregar_env()
    chave = os.environ.get("CHAVE_SERVIDOR", "").strip()
    if not chave_configurada(chave):
        # Compatibilidade com instalações que guardam a chave local com o nome antigo.
        chave = os.environ.get("XAI_API_KEY", "").strip() or chave
    modelo = (os.environ.get("MODELO_SERVIDOR", "").strip() or os.environ.get("XAI_MODEL", "").strip()
              or MODELO_PADRAO)
    base = (os.environ.get("SERVIDOR_IA_BASE", "").strip() or os.environ.get("XAI_API_BASE", "").strip()
            or BASE_PADRAO).rstrip("/")
    update_url = os.environ.get("UPDATE_BASE_URL", "").strip() or URL_ATUALIZACAO_PADRAO
    servidor_licencas = os.environ.get("SERVIDOR_LICENCAS_URL", "").strip().rstrip("/")
    chave_licenca = os.environ.get("CHAVE_LICENCA", "").strip()
    ok = chave_configurada(chave)
    ollama_local = eh_ollama_local(base)
    if ollama_local and not ok:
        # O Ollama local nao exige chave: aceita "ollama" (ou nenhuma) sem reclamar.
        chave = "ollama"
        ok = True

    if servidor_licencas.lower() in VALORES_MODO_DIRETO:
        servidor_licencas = ""  # modo direto pedido explicitamente
    elif not servidor_licencas and not ok:
        # Instalação limpa do cliente (sem chave local): usa o servidor de licenças na nuvem.
        servidor_licencas = URL_LICENCAS_PADRAO
    modo_licenca = bool(servidor_licencas)

    if exigir_chave and not ok and not modo_licenca:
        raise ConfiguracaoError(
            "Servidor Clip Digital não configurado. Insira sua chave de licença para continuar."
        )

    return {
        "api_key": chave,
        "modelo": modelo,
        "base": base,
        "update_base_url": update_url,
        "chave_ok": ok,
        "ollama_local": ollama_local,
        "servidor_licencas_url": servidor_licencas,
        "chave_licenca": chave_licenca if licenca_configurada(chave_licenca) else "",
        "modo_licenca": modo_licenca,
    }


def salvar_no_env(nome: str, valor: str, caminho: Path = ARQUIVO_ENV) -> None:
    """Grava NOME=valor no .env, preservando todas as outras linhas (comentários inclusive)."""
    valor = str(valor).replace("\n", "").replace("\r", "").strip()
    linhas = []
    if caminho.is_file():
        linhas = caminho.read_text(encoding="utf-8-sig").splitlines()
    padrao = re.compile(r"^\s*(export\s+)?" + re.escape(nome) + r"\s*=")
    encontrado = False
    novas = []
    for linha in linhas:
        if padrao.match(linha):
            if not encontrado:
                novas.append(f"{nome}={valor}")
                encontrado = True
            continue
        novas.append(linha)
    if not encontrado:
        novas.append(f"{nome}={valor}")
    temporario = caminho.with_name(caminho.name + ".tmp")
    temporario.write_text("\n".join(novas) + "\n", encoding="utf-8")
    os.replace(temporario, caminho)
    os.environ[nome] = valor


def _identificadores_do_sistema() -> list:
    partes = [platform.system(), platform.machine()]
    if os.name == "nt":
        try:
            import winreg  # só existe no Windows

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
            ) as chave:
                guid, _ = winreg.QueryValueEx(chave, "MachineGuid")
                partes.append(str(guid))
        except OSError:
            pass
    else:
        for caminho in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                conteudo = Path(caminho).read_text(encoding="utf-8").strip()
                if conteudo:
                    partes.append(conteudo)
                    break
            except OSError:
                continue
    partes.append(socket.gethostname() or platform.node())
    try:
        partes.append(os.getlogin())
    except OSError:
        partes.append(os.environ.get("USERNAME") or os.environ.get("USER") or "")
    if len(partes) <= 3:
        partes.append(str(uuid.getnode()))
    return partes


def nome_do_pc() -> str:
    return socket.gethostname() or platform.node() or "computador"


def obter_machine_id() -> str:
    """Identificador estável deste computador (SHA-256), guardado em .machine_id."""
    try:
        salvo = ARQUIVO_MACHINE_ID.read_text(encoding="utf-8").strip()
        if re.fullmatch(r"[0-9a-f]{64}", salvo):
            return salvo
    except OSError:
        pass
    bruto = "contabilidade-api|" + "|".join(_identificadores_do_sistema())
    machine_id = hashlib.sha256(bruto.encode("utf-8")).hexdigest()
    try:
        ARQUIVO_MACHINE_ID.write_text(machine_id + "\n", encoding="utf-8")
    except OSError:
        pass
    return machine_id
