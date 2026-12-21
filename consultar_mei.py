#!/usr/bin/env python3
"""Protótipo: envia dados de um MEI para a servidor Clip Digital e mostra a análise tributária.

Usa apenas a biblioteca padrão do Python 3 (sem dependências externas).

Exemplos:
  python3 consultar_mei.py --dry-run          # mostra o payload, não chama a API e não precisa de chave
  python3 consultar_mei.py                   # consulta real
  python3 consultar_mei.py --arquivo outro.json
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from config import ConfiguracaoError, obter_configuracao

PASTA_PROJETO = Path(__file__).resolve().parent
ARQUIVO_PADRAO = PASTA_PROJETO / "dados_teste_mei.json"
ARQUIVO_REGRAS = PASTA_PROJETO / "regras_tributarias_2027.json"
TIMEOUT_SEGUNDOS = 120

INSTRUCOES_SISTEMA = (
    "Você é um assistente de contabilidade brasileiro especializado em tributação de 2027. "
    "Responda sempre e exclusivamente em português do Brasil, de forma clara, objetiva e organizada. "
    "Considere a legislação brasileira aplicável em 2027, incluindo: o MEI e a Lei Complementar "
    "238/2026 (teto de faturamento de R$ 110 mil em 2027 e R$ 140 mil em 2028, até 2 empregados); "
    "o DAS-MEI; o Simples Nacional; a reforma tributária com a CBS e o IBS (CBS substituindo "
    "PIS/Cofins em 2027, IBS com alíquota de 0,1% em 2027 e 2028); e o IRPF. "
    "Ao analisar os dados enviados, apresente: (1) resumo da situação do contribuinte; "
    "(2) análise do enquadramento no teto do MEI e margem restante; (3) obrigações e riscos "
    "identificados (por exemplo, recebimentos via PIX no CPF); (4) recomendações práticas; "
    "(5) pontos que devem ser confirmados com um contador e ressalvas sobre mudanças ainda em "
    "tramitação. Não invente valores de leis; se não tiver certeza de algum dado, diga isso."
)


def carregar_dados(caminho: Path) -> dict:
    if not caminho.is_file():
        raise FileNotFoundError(f"Arquivo de dados não encontrado: {caminho}")
    with caminho.open(encoding="utf-8") as f:
        return json.load(f)


def carregar_regras_mei() -> dict:
    """Lê o módulo MEI da base regras_tributarias_2027.json, se existir."""
    try:
        base = json.loads(ARQUIVO_REGRAS.read_text(encoding="utf-8"))
        return {
            "versao": base.get("versao"),
            "atualizado_em": base.get("atualizado_em"),
            "modulo_mei": (base.get("modulos") or {}).get("mei"),
        }
    except (OSError, json.JSONDecodeError):
        return {}


def montar_payload(dados: dict, modelo: str) -> dict:
    regras = carregar_regras_mei()
    partes = []
    if regras.get("modulo_mei"):
        partes.append(
            f"Base de regras tributárias 2027 (versão {regras.get('versao')}, "
            f"atualizada em {regras.get('atualizado_em')}), módulo MEI:\n"
            + json.dumps(regras["modulo_mei"], ensure_ascii=False, indent=2)
        )
    partes.append(
        "Analise os dados do MEI abaixo (em JSON) e responda à dúvida tributária indicada.\n\n"
        + json.dumps(dados, ensure_ascii=False, indent=2)
    )
    pergunta = "\n\n".join(partes)
    return {
        "model": modelo,
        "messages": [
            {"role": "system", "content": INSTRUCOES_SISTEMA},
            {"role": "user", "content": pergunta},
        ],
        "stream": False,
    }


def chamar_api(base: str, chave: str, payload: dict) -> dict:
    url = f"{base}/chat/completions"
    cabecalhos = {"Content-Type": "application/json", "Accept": "application/json"}
    if chave:
        cabecalhos["Authorization"] = f"Bearer {chave}"
    requisicao = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers=cabecalhos,
    )
    with urllib.request.urlopen(requisicao, timeout=TIMEOUT_SEGUNDOS) as resposta:
        return json.loads(resposta.read().decode("utf-8"))


def extrair_texto(resposta: dict) -> str:
    try:
        conteudo = resposta["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return json.dumps(resposta, ensure_ascii=False, indent=2)
    if isinstance(conteudo, list):  # formato com blocos
        return "".join(p.get("text", "") for p in conteudo if isinstance(p, dict))
    return conteudo or ""


def linha(caractere: str = "-", largura: int = 70) -> str:
    return caractere * largura


def exibir_resposta(resposta: dict, modelo_pedido: str) -> None:
    uso = resposta.get("usage") or {}
    print()
    print(linha("="))
    print("  ANÁLISE TRIBUTÁRIA — SISTEMA DE CONTABILIDADE REMOTA (protótipo)")
    print(linha("="))
    print(f"Modelo usado : {resposta.get('model', modelo_pedido)}")
    print(
        "Tokens       : "
        f"entrada {uso.get('prompt_tokens', '?')} | "
        f"saída {uso.get('completion_tokens', '?')} | "
        f"total {uso.get('total_tokens', '?')}"
    )
    print(linha())
    print(extrair_texto(resposta).strip())
    print(linha("="))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Consulta a servidor Clip Digital com dados de um MEI e mostra a análise tributária."
    )
    parser.add_argument(
        "--arquivo",
        type=Path,
        default=ARQUIVO_PADRAO,
        help="Arquivo JSON com os dados do MEI (padrão: dados_teste_mei.json na pasta do projeto).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Valida o JSON e mostra o payload que seria enviado, sem chamar a API e sem precisar de chave.",
    )
    args = parser.parse_args()

    try:
        dados = carregar_dados(args.arquivo)
    except FileNotFoundError as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as erro:
        print(f"Erro: o arquivo {args.arquivo} não é um JSON válido ({erro}).", file=sys.stderr)
        return 1

    if args.dry_run:
        cfg = obter_configuracao(exigir_chave=False)
        payload = montar_payload(dados, cfg["modelo"])
        chave_ok = bool(cfg["api_key"]) and not cfg["api_key"].startswith("cole_")
        print(linha("="))
        print("  DRY-RUN — nenhuma chamada à API foi feita")
        print(linha("="))
        print(f"Arquivo de dados : {args.arquivo} (JSON válido)")
        regras = carregar_regras_mei()
        print(
            "Base de regras   : "
            + (f"{ARQUIVO_REGRAS.name} versão {regras.get('versao')} ({regras.get('atualizado_em')})"
               if regras.get("modulo_mei") else "não encontrada (seguindo só com as instruções fixas)")
        )
        print(f"Endpoint         : {cfg['base']}/chat/completions")
        print(f"Modelo           : {cfg['modelo']}")
        print(f"Configuração do servidor: {'configurada' if chave_ok else 'NÃO configurada (necessária só para a consulta real)'}")
        print(linha())
        print("Payload que seria enviado:")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print(linha("="))
        return 0

    try:
        cfg = obter_configuracao(exigir_chave=True)
    except ConfiguracaoError as erro:
        print(f"Erro de configuração:\n{erro}", file=sys.stderr)
        return 2

    payload = montar_payload(dados, cfg["modelo"])
    print(f"Enviando dados de {args.arquivo.name} para o servidor Clip Digital...")
    try:
        resposta = chamar_api(cfg["base"], cfg["api_key"], payload)
    except urllib.error.HTTPError as erro:
        corpo = erro.read().decode("utf-8", errors="replace")
        print(f"Erro HTTP {erro.code} do servidor Clip Digital: {erro.reason}", file=sys.stderr)
        if corpo:
            print(corpo, file=sys.stderr)
        if erro.code in (401, 403):
            print("Fale com o suporte da Clip Digital.", file=sys.stderr)
        return 3
    except urllib.error.URLError as erro:
        print(f"Erro de conexão com o servidor Clip Digital: {erro.reason}", file=sys.stderr)
        return 4
    except TimeoutError:
        print("Tempo esgotado aguardando a resposta do servidor Clip Digital.", file=sys.stderr)
        return 4

    exibir_resposta(resposta, cfg["modelo"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
