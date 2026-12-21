#!/usr/bin/env python3
"""Atualizador diário do Clip Digital.

Verifica UPDATE_BASE_URL (endereço que contém um manifesto.json com a versão
e a lista de arquivos). Se houver versão mais nova, faz backup em backups/
e baixa os arquivos listados, validando SHA-256 (e o JSON, quando for .json).

Se UPDATE_BASE_URL não estiver configurado, ou se o servidor estiver fora do ar,
apenas informa de forma amigável e sai com código 0.

Uso:
  python atualizador.py            # verifica e atualiza se houver versão nova
  python atualizador.py --somente-verificar
  python atualizador.py --gerar-manifesto   # gera manifesto.json local com hashes atuais
"""

import argparse
import datetime
import hashlib
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from config import PASTA_PROJETO, obter_configuracao

ARQUIVO_REGRAS = PASTA_PROJETO / "regras_tributarias_2027.json"
ARQUIVO_MANIFESTO = PASTA_PROJETO / "manifesto.json"
PASTA_BACKUPS = PASTA_PROJETO / "backups"
PASTA_LOGS = PASTA_PROJETO / "logs"
TIMEOUT = 30
TAMANHO_MAXIMO = 20 * 1024 * 1024

# Somente estes tipos de arquivo podem ser atualizados remotamente.
EXTENSOES_PERMITIDAS = {".json", ".py", ".md", ".txt", ".bat", ".example"}
NOMES_PROIBIDOS = {".env", "manifesto.json", ".machine_id", "licencas.json"}
# Arquivos que ficam somente na base do Biruim (servidor de licenças) e nunca vão para o cliente.
ARQUIVOS_SO_DO_SERVIDOR = {"servidor_licencas.py", "gerenciar_licencas.py", "licencas.json", ".machine_id", ".env"}


def registrar(mensagem: str) -> None:
    print(mensagem)
    try:
        PASTA_LOGS.mkdir(exist_ok=True)
        agora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with (PASTA_LOGS / "atualizador.log").open("a", encoding="utf-8") as f:
            f.write(f"[{agora}] {mensagem}\n")
    except OSError:
        pass


def sha256_arquivo(caminho: Path) -> str:
    h = hashlib.sha256()
    with caminho.open("rb") as f:
        for bloco in iter(lambda: f.read(65536), b""):
            h.update(bloco)
    return h.hexdigest()


def versao_tupla(versao: str):
    partes = []
    for p in str(versao).strip().lstrip("vV").split("."):
        digitos = "".join(c for c in p if c.isdigit())
        partes.append(int(digitos) if digitos else 0)
    while len(partes) < 3:
        partes.append(0)
    return tuple(partes)


def versao_local() -> str:
    versoes = []
    for caminho in (ARQUIVO_REGRAS, ARQUIVO_MANIFESTO):
        try:
            dados = json.loads(caminho.read_text(encoding="utf-8"))
            if dados.get("versao"):
                versoes.append(str(dados["versao"]))
        except (OSError, json.JSONDecodeError, AttributeError):
            continue
    if not versoes:
        return "0.0.0"
    return max(versoes, key=versao_tupla)


def gerar_manifesto() -> dict:
    arquivos = []
    for nome in sorted(p.name for p in PASTA_PROJETO.iterdir() if p.is_file()):
        if nome in {".env", "manifesto.json"} or nome in ARQUIVOS_SO_DO_SERVIDOR or nome.endswith(".zip"):
            continue
        if Path(nome).suffix.lower() not in EXTENSOES_PERMITIDAS and not nome.startswith("."):
            continue
        arquivos.append({"nome": nome, "sha256": sha256_arquivo(PASTA_PROJETO / nome)})
    return {
        "versao": versao_local() if ARQUIVO_REGRAS.is_file() else "1.0.0",
        "atualizado_em": datetime.date.today().isoformat(),
        "arquivos": arquivos,
    }


def baixar(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "contabilidade-api-atualizador/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        dados = resp.read(TAMANHO_MAXIMO + 1)
    if len(dados) > TAMANHO_MAXIMO:
        raise ValueError(f"Arquivo grande demais: {url}")
    return dados


def nome_seguro(nome: str) -> bool:
    if not nome or nome in NOMES_PROIBIDOS or nome in ARQUIVOS_SO_DO_SERVIDOR:
        return False
    if "/" in nome or "\\" in nome or ".." in nome or Path(nome).name != nome:
        return False
    sufixo = Path(nome).suffix.lower()
    return sufixo in EXTENSOES_PERMITIDAS


def url_do_manifesto(base: str) -> str:
    if base.lower().split("?")[0].endswith(".json"):
        return base
    return base.rstrip("/") + "/manifesto.json"


def verificar(somente_verificar: bool = False) -> dict:
    """Executa a verificação. Sempre devolve um dict com status e mensagem."""
    cfg = obter_configuracao(exigir_chave=False)
    base = cfg["update_base_url"]
    local = versao_local()

    if not base:
        msg = (
            f"Atualização automática não configurada (UPDATE_BASE_URL vazio). "
            f"O sistema continua usando as regras locais, versão {local}."
        )
        registrar(msg)
        return {"status": "nao_configurado", "mensagem": msg, "versao_local": local}

    url_manifesto = url_do_manifesto(base)
    try:
        manifesto = json.loads(baixar(url_manifesto).decode("utf-8-sig"))
        remota = str(manifesto["versao"])
    except (urllib.error.URLError, TimeoutError, OSError) as erro:
        msg = f"Não foi possível acessar o servidor de atualização ({erro}). Continuando com a versão local {local}."
        registrar(msg)
        return {"status": "offline", "mensagem": msg, "versao_local": local}
    except (json.JSONDecodeError, KeyError, ValueError, UnicodeDecodeError) as erro:
        msg = f"O manifesto remoto é inválido ({erro}). Continuando com a versão local {local}."
        registrar(msg)
        return {"status": "manifesto_invalido", "mensagem": msg, "versao_local": local}

    if versao_tupla(remota) <= versao_tupla(local):
        msg = f"O sistema já está atualizado (versão local {local}, versão no servidor {remota})."
        registrar(msg)
        return {"status": "atualizado", "mensagem": msg, "versao_local": local, "versao_remota": remota}

    if somente_verificar:
        msg = f"Há uma versão nova disponível: {remota} (local {local})."
        registrar(msg)
        return {"status": "nova_versao", "mensagem": msg, "versao_local": local, "versao_remota": remota}

    base_arquivos = url_manifesto.rsplit("/", 1)[0] + "/"
    arquivos = manifesto.get("arquivos") or [{"nome": ARQUIVO_REGRAS.name}]
    baixados = {}
    for item in arquivos:
        nome = item.get("nome", "") if isinstance(item, dict) else str(item)
        if not nome_seguro(nome):
            registrar(f"Ignorado arquivo não permitido no manifesto: {nome!r}")
            continue
        try:
            conteudo = baixar(urllib.parse.urljoin(base_arquivos, urllib.parse.quote(nome)))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as erro:
            msg = f"Falha ao baixar {nome} ({erro}). Nada foi alterado; continua a versão {local}."
            registrar(msg)
            return {"status": "erro_download", "mensagem": msg, "versao_local": local}
        esperado = (item.get("sha256") or "").lower() if isinstance(item, dict) else ""
        obtido = hashlib.sha256(conteudo).hexdigest()
        if esperado and esperado != obtido:
            msg = f"SHA-256 de {nome} não confere. Nada foi alterado; continua a versão {local}."
            registrar(msg)
            return {"status": "hash_invalido", "mensagem": msg, "versao_local": local}
        if nome.lower().endswith(".json"):
            try:
                json.loads(conteudo.decode("utf-8-sig"))
            except (json.JSONDecodeError, UnicodeDecodeError) as erro:
                msg = f"O arquivo {nome} baixado não é um JSON válido ({erro}). Nada foi alterado."
                registrar(msg)
                return {"status": "json_invalido", "mensagem": msg, "versao_local": local}
        baixados[nome] = conteudo

    if ARQUIVO_REGRAS.name not in baixados and not baixados:
        msg = "O manifesto novo não lista arquivos válidos para baixar. Nada foi alterado."
        registrar(msg)
        return {"status": "sem_arquivos", "mensagem": msg, "versao_local": local}

    # Backup dos arquivos que serão substituídos
    carimbo = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    destino_backup = PASTA_BACKUPS / f"{carimbo}-v{local}"
    destino_backup.mkdir(parents=True, exist_ok=True)
    for nome in list(baixados) + [ARQUIVO_MANIFESTO.name]:
        origem = PASTA_PROJETO / nome
        if origem.is_file():
            shutil.copy2(origem, destino_backup / nome)

    for nome, conteudo in baixados.items():
        temporario = PASTA_PROJETO / (nome + ".novo")
        temporario.write_bytes(conteudo)
        os.replace(temporario, PASTA_PROJETO / nome)

    manifesto_local = dict(manifesto)
    manifesto_local["versao"] = remota
    ARQUIVO_MANIFESTO.write_text(json.dumps(manifesto_local, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    nova_local = versao_local()
    msg = (
        f"Atualização aplicada: versão {local} -> {remota}. "
        f"Arquivos: {', '.join(sorted(baixados))}. Backup em {destino_backup.relative_to(PASTA_PROJETO)}/."
    )
    registrar(msg)
    return {
        "status": "atualizado_agora",
        "mensagem": msg,
        "versao_local": nova_local,
        "versao_anterior": local,
        "versao_remota": remota,
        "arquivos": sorted(baixados),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verifica e aplica atualizações diárias do sistema.")
    parser.add_argument("--somente-verificar", action="store_true", help="Só informa se há versão nova, sem baixar.")
    parser.add_argument("--gerar-manifesto", action="store_true", help="Gera manifesto.json local com os hashes SHA-256 atuais.")
    args = parser.parse_args()

    if args.gerar_manifesto:
        m = gerar_manifesto()
        ARQUIVO_MANIFESTO.write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"manifesto.json gerado com {len(m['arquivos'])} arquivos (versão {m['versao']}).")
        return 0

    try:
        verificar(somente_verificar=args.somente_verificar)
    except Exception as erro:  # nunca travar a abertura do sistema
        registrar(f"Aviso: a verificação de atualização não pôde ser concluída ({erro}). O sistema continua normalmente.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
