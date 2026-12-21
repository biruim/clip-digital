#!/usr/bin/env python3
"""Interface web local do Clip Digital.

Usa apenas a biblioteca padrão do Python 3. Sobe um servidor em
http://127.0.0.1:8765 e abre o navegador automaticamente.

Dois modos:
  - Modo direto (SERVIDOR_LICENCAS_URL vazio): usa a configuração local deste computador.
  - Modo licença (SERVIDOR_LICENCAS_URL preenchido): pede o código de licença e envia
    as consultas pelo servidor de licenças do Biruim (proxy), sem chave local.

Uso:
  python app_web.py           # inicia o sistema e abre o navegador
  python app_web.py --check   # testa inicialização e rotas, sem abrir o navegador, e sai
  python app_web.py --sem-navegador
  python app_web.py --porta 8766
"""

import argparse
import datetime
import json
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from config import (
    PASTA_PROJETO,
    ConfiguracaoError,
    nome_do_pc,
    obter_configuracao,
    obter_machine_id,
    salvar_no_env,
)
import atualizador

HOST = "127.0.0.1"
PORTA_PADRAO = 8765
TIMEOUT_API = 180
LIMITE_ARQUIVO = 400_000  # caracteres do arquivo enviados no contexto
LIMITE_CORPO = 5 * 1024 * 1024
TIMEOUT_LICENCA = 30

ARQUIVO_REGRAS = PASTA_PROJETO / "regras_tributarias_2027.json"
PASTA_LOGS = PASTA_PROJETO / "logs"

NOMES_MODULOS = {
    "mei": "MEI",
    "pessoa_fisica": "Pessoa Física",
    "cnpj_grandes_empresas": "CNPJ e Grandes Empresas",
    "importacao_exportacao": "Importação e Exportação",
    "atualizacoes_diarias": "Atualizações Diárias",
}

# Ordem e rótulos das seções do boletim "Atualizações Diárias".
SECOES_BOLETIM = [
    ("em_vigor", "Publicada / Em vigor"),
    ("em_breve", "Começa a valer em breve"),
    ("tramitacao", "No Congresso / Em tramitação"),
]


def boletim_atualizacoes(regras: dict) -> dict:
    """Monta o boletim do módulo Atualizações Diárias a partir da base de regras."""
    mod = (regras.get("modulos") or {}).get("atualizacoes_diarias") or {}
    novidades = [n for n in (mod.get("novidades") or []) if isinstance(n, dict)]
    secoes = []
    for chave, rotulo in SECOES_BOLETIM:
        itens = [n for n in novidades if n.get("status") == chave]
        secoes.append({"status": chave, "rotulo": rotulo, "itens": itens})
    return {
        "nome": mod.get("nome") or "Atualizações Diárias",
        "descricao": mod.get("descricao") or "",
        "atualizado_em": regras.get("atualizado_em"),
        "versao": regras.get("versao"),
        "total": len(novidades),
        "secoes": secoes,
    }


def carregar_regras() -> dict:
    try:
        return json.loads(ARQUIVO_REGRAS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


# Última situação conhecida da licença (atualizada ao verificar/consultar).
ESTADO_LICENCA = {"autenticado": False, "dados": {}, "erro": ""}


def info_sistema() -> dict:
    cfg = obter_configuracao(exigir_chave=False)
    regras = carregar_regras()
    modulos = regras.get("modulos") or {}
    modo_licenca = cfg["modo_licenca"]
    info = {
        "versao_regras": atualizador.versao_local(),
        "atualizado_em": regras.get("atualizado_em"),
        "modelo": cfg["modelo"],
        "chave_configurada": True if modo_licenca else cfg["chave_ok"],
        "modo_licenca": modo_licenca,
        "atualizacao_configurada": bool(cfg["update_base_url"]),
        "modulos": [
            {"id": k, "nome": (modulos.get(k) or {}).get("nome") or v}
            for k, v in NOMES_MODULOS.items()
        ],
        "boletim": boletim_atualizacoes(regras),
    }
    if modo_licenca:
        lic = estado_licenca(verificar_remoto=True)
        info["licenca"] = lic
        info["autenticado"] = bool(lic.get("autenticado"))
    else:
        info["autenticado"] = True
    return info


# ---------------------------------------------------------------- modo licença

def chamar_servidor_licencas(caminho: str, dados: dict, timeout: int) -> tuple:
    """Envia um POST JSON ao servidor de licenças. Devolve (codigo_http, dict)."""
    cfg = obter_configuracao(exigir_chave=False)
    url = cfg["servidor_licencas_url"] + caminho
    req = urllib.request.Request(
        url,
        data=json.dumps(dados, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "User-Agent": "contabilidade-api-cliente/1.1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as erro:
        try:
            corpo = json.loads(erro.read().decode("utf-8"))
            if not isinstance(corpo, dict):
                corpo = {"erro": str(corpo)}
        except (ValueError, OSError):
            corpo = {"erro": f"O servidor de licenças respondeu com erro HTTP {erro.code}."}
        corpo.setdefault("erro", f"O servidor de licenças respondeu com erro HTTP {erro.code}.")
        return erro.code, corpo


def _sem_conexao(erro) -> dict:
    return {"autenticado": False, "erro": (
        f"Não foi possível conectar ao servidor de licenças ({erro}). "
        "Verifique a internet e tente novamente; se continuar, avise o responsável pelo sistema."
    )}


def verificar_licenca(chave: str) -> tuple:
    """Valida a licença no servidor. Devolve (codigo_http, dict para a tela)."""
    chave = "".join(str(chave or "").split()).upper()
    if not chave:
        return 400, {"autenticado": False, "erro": "Digite o código de licença."}
    try:
        codigo, resp = chamar_servidor_licencas(
            "/api/auth/verificar",
            {"chave_licenca": chave, "machine_id": obter_machine_id(), "nome_pc": nome_do_pc()},
            TIMEOUT_LICENCA,
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as erro:
        falha = _sem_conexao(erro)
        ESTADO_LICENCA.update(autenticado=False, dados={}, erro=falha["erro"])
        return 502, falha
    if codigo == 200 and resp.get("ok"):
        try:
            salvar_no_env("CHAVE_LICENCA", chave)
        except OSError as erro:
            resp["aviso"] = f"Licença válida, mas não foi possível gravar a configuração ({erro})."
        ESTADO_LICENCA.update(autenticado=True, dados=resp, erro="")
        saida = dict(resp)
        saida["autenticado"] = True
        return 200, saida
    motivo = resp.get("erro") or "Licença recusada."
    ESTADO_LICENCA.update(autenticado=False, dados={}, erro=motivo)
    return (codigo if codigo >= 400 else 403), {"autenticado": False, "erro": motivo}


def estado_licenca(verificar_remoto: bool = False) -> dict:
    cfg = obter_configuracao(exigir_chave=False)
    if not cfg["modo_licenca"]:
        return {"modo_licenca": False, "autenticado": True}
    if verificar_remoto and cfg["chave_licenca"]:
        verificar_licenca(cfg["chave_licenca"])
    elif not cfg["chave_licenca"]:
        ESTADO_LICENCA.update(autenticado=False, dados={})
    dados = ESTADO_LICENCA["dados"]
    saida = {
        "modo_licenca": True,
        "autenticado": ESTADO_LICENCA["autenticado"],
        "tem_licenca_salva": bool(cfg["chave_licenca"]),
    }
    for campo in ("nome_cliente", "limite_consultas_mes", "consultas_usadas", "consultas_restantes", "validade", "mensagem"):
        if campo in dados:
            saida[campo] = dados[campo]
    if not ESTADO_LICENCA["autenticado"] and ESTADO_LICENCA.get("erro"):
        saida["erro"] = ESTADO_LICENCA["erro"]
    return saida


def trocar_licenca() -> dict:
    try:
        salvar_no_env("CHAVE_LICENCA", "")
    except OSError:
        pass
    ESTADO_LICENCA.update(autenticado=False, dados={})
    return {"ok": True, "autenticado": False}


def consultar_via_licenca(modulo: str, pergunta: str, arquivo_nome: str, arquivo_conteudo: str) -> tuple:
    cfg = obter_configuracao(exigir_chave=False)
    if not cfg["chave_licenca"]:
        return 401, {"erro": "Ative o sistema com o seu código de licença antes de consultar.", "precisa_licenca": True}
    if not ESTADO_LICENCA["autenticado"]:
        codigo, r = verificar_licenca(cfg["chave_licenca"])
        if codigo != 200:
            return codigo, {"erro": r.get("erro", "Licença recusada."), "precisa_licenca": True}
        cfg = obter_configuracao(exigir_chave=False)
    try:
        codigo, resp = chamar_servidor_licencas(
            "/api/proxy/consultar",
            {
                "chave_licenca": cfg["chave_licenca"],
                "machine_id": obter_machine_id(),
                "modulo": modulo,
                "pergunta": pergunta,
                "arquivo_nome": arquivo_nome,
                "arquivo_conteudo": arquivo_conteudo,
            },
            TIMEOUT_API + 30,
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as erro:
        return 502, _sem_conexao(erro)
    if codigo != 200 or resp.get("erro"):
        if codigo in (401, 403):
            ESTADO_LICENCA.update(autenticado=False, dados={})
            resp["precisa_licenca"] = True
        return (codigo if codigo >= 400 else 502), resp
    for campo in ("nome_cliente", "limite_consultas_mes", "consultas_usadas", "consultas_restantes"):
        if campo in resp:
            ESTADO_LICENCA["dados"][campo] = resp[campo]
    registrar_consulta(modulo, {"total_tokens": (resp.get("tokens") or {}).get("total", "?")}, arquivo_nome)
    return 200, resp


def registrar_consulta(modulo: str, uso: dict, arquivo: str) -> None:
    try:
        PASTA_LOGS.mkdir(exist_ok=True)
        agora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with (PASTA_LOGS / "consultas.log").open("a", encoding="utf-8") as f:
            f.write(
                f"[{agora}] modulo={modulo} arquivo={arquivo or '-'} "
                f"tokens_total={uso.get('total_tokens', '?')}\n"
            )
    except OSError:
        pass


def montar_mensagens(modulo: str, pergunta: str, arquivo_nome: str, arquivo_conteudo: str) -> list:
    regras = carregar_regras()
    modulos = regras.get("modulos") or {}
    nome = NOMES_MODULOS.get(modulo, modulo)
    sistema = (
        "Você é um assistente de contabilidade brasileiro especializado na legislação tributária de 2027. "
        "Responda sempre e exclusivamente em português do Brasil, de forma clara, objetiva e organizada, "
        f"com foco no módulo: {nome}. "
        "Use como referência principal a base de regras abaixo (em JSON). "
        "Não invente valores de leis; se algo não estiver na base e você não tiver certeza, diga isso "
        "e recomende confirmar com a contadora responsável. "
        "Quando houver um arquivo anexado (XML de NF-e, CSV, TXT ou JSON), analise os dados dele. "
        "Estruture a resposta em: resumo, análise, riscos/alertas, recomendações práticas e pontos a confirmar.\n\n"
        f"Base de regras (versão {regras.get('versao', '?')}, atualizada em {regras.get('atualizado_em', '?')}):\n"
        + json.dumps({"modulo_selecionado": modulos.get(modulo), "todos_os_modulos": modulos},
                     ensure_ascii=False, indent=1)
    )
    instrucoes_modulo = (modulos.get(modulo) or {}).get("instrucoes_resposta") if isinstance(modulos.get(modulo), dict) else None
    if instrucoes_modulo:
        sistema = str(instrucoes_modulo) + "\n\n" + sistema

    usuario = f"Módulo: {nome}\n\nPergunta:\n{pergunta.strip()}"
    if arquivo_conteudo:
        conteudo = arquivo_conteudo
        aviso = ""
        if len(conteudo) > LIMITE_ARQUIVO:
            conteudo = conteudo[:LIMITE_ARQUIVO]
            aviso = f"\n(Arquivo cortado em {LIMITE_ARQUIVO} caracteres.)"
        usuario += f"\n\nArquivo anexado: {arquivo_nome or 'arquivo'}{aviso}\n---\n{conteudo}\n---"
    return [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}]


def cabecalhos_api(cfg: dict) -> dict:
    """Cabecalhos da chamada. Sem chave, nao envia Authorization."""
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    if cfg.get("api_key"):
        h["Authorization"] = f"Bearer {cfg['api_key']}"
    return h


def chamar_servidor_ia(cfg: dict, mensagens: list) -> dict:
    payload = {"model": cfg["modelo"], "messages": mensagens, "stream": False}
    req = urllib.request.Request(
        f"{cfg['base']}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers=cabecalhos_api(cfg),
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_API) as resp:
        return json.loads(resp.read().decode("utf-8"))


def extrair_texto(resposta: dict) -> str:
    try:
        conteudo = resposta["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return json.dumps(resposta, ensure_ascii=False, indent=2)
    if isinstance(conteudo, list):
        return "".join(p.get("text", "") for p in conteudo if isinstance(p, dict))
    return conteudo or ""


def consultar(dados: dict) -> tuple:
    modulo = str(dados.get("modulo") or "mei")
    if modulo not in NOMES_MODULOS:
        return 400, {"erro": "Módulo inválido."}
    pergunta = str(dados.get("pergunta") or "").strip()
    arquivo_conteudo = str(dados.get("arquivo_conteudo") or "")
    arquivo_nome = Path(str(dados.get("arquivo_nome") or "")).name
    if not pergunta and not arquivo_conteudo:
        return 400, {"erro": "Digite uma pergunta ou carregue um arquivo antes de consultar."}
    if not pergunta:
        pergunta = "Analise o arquivo anexado e aponte pontos tributários relevantes, riscos e recomendações."

    if obter_configuracao(exigir_chave=False)["modo_licenca"]:
        return consultar_via_licenca(modulo, pergunta, arquivo_nome, arquivo_conteudo)

    try:
        cfg = obter_configuracao(exigir_chave=True)
    except ConfiguracaoError as erro:
        return 400, {"erro": str(erro)}

    mensagens = montar_mensagens(modulo, pergunta, arquivo_nome, arquivo_conteudo)
    try:
        resposta = chamar_servidor_ia(cfg, mensagens)
    except urllib.error.HTTPError as erro:
        corpo = erro.read().decode("utf-8", errors="replace")[:500]
        msg = f"O servidor Clip Digital respondeu com erro HTTP {erro.code}."
        if erro.code in (401, 403):
            msg += " Fale com o suporte da Clip Digital."
        elif corpo:
            msg += " " + corpo
        return 502, {"erro": msg}
    except (urllib.error.URLError, TimeoutError, OSError) as erro:
        return 502, {"erro": f"Não foi possível conectar ao servidor Clip Digital ({erro}). Verifique a internet."}
    except json.JSONDecodeError:
        return 502, {"erro": "O servidor Clip Digital devolveu uma resposta inesperada."}

    uso = resposta.get("usage") or {}
    registrar_consulta(modulo, uso, arquivo_nome)
    return 200, {
        "resposta": extrair_texto(resposta).strip(),
        "modelo": resposta.get("model", cfg["modelo"]),
        "tokens": {
            "entrada": uso.get("prompt_tokens"),
            "saida": uso.get("completion_tokens"),
            "total": uso.get("total_tokens"),
        },
        "versao_regras": atualizador.versao_local(),
    }


PAGINA = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Clip Digital</title>
<style>
  :root { --azul:#1f4e79; --azul2:#2e75b6; --fundo:#f4f6f9; --borda:#d6dce5; --texto:#222; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: "Segoe UI", Arial, sans-serif; background:var(--fundo); color:var(--texto); }
  header { background:var(--azul); color:#fff; padding:18px 28px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; }
  header h1 { margin:0; font-size:22px; }
  header .info { font-size:13px; opacity:.95; text-align:right; }
  main { max-width:1000px; margin:24px auto; padding:0 16px; display:grid; gap:18px; }
  .cartao { background:#fff; border:1px solid var(--borda); border-radius:10px; padding:20px; box-shadow:0 1px 3px rgba(0,0,0,.05); }
  label { font-weight:600; display:block; margin-bottom:6px; }
  select, textarea { width:100%; padding:10px; border:1px solid var(--borda); border-radius:6px; font-size:15px; font-family:inherit; }
  textarea { min-height:130px; resize:vertical; }
  .linha { display:flex; gap:12px; align-items:center; flex-wrap:wrap; margin-top:12px; }
  button { background:var(--azul2); color:#fff; border:0; border-radius:6px; padding:10px 18px; font-size:15px; cursor:pointer; }
  button:hover { background:var(--azul); }
  button:disabled { opacity:.6; cursor:wait; }
  button.secundario { background:#fff; color:var(--azul); border:1px solid var(--azul2); }
  .arquivo { font-size:14px; color:#444; }
  .aviso { background:#fff8e1; border:1px solid #f0d58c; padding:10px 12px; border-radius:6px; font-size:14px; margin-bottom:12px; }
  .erro { background:#fdecea; border:1px solid #f5b7b1; color:#922b21; padding:10px 12px; border-radius:6px; white-space:pre-wrap; }
  .meta { font-size:13px; color:#555; margin-bottom:10px; }
  #resposta { white-space:pre-wrap; line-height:1.55; font-size:15px; }
  .modulos { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:10px; }
  .modulo { border:2px solid var(--borda); border-radius:8px; padding:12px; cursor:pointer; text-align:center; font-weight:600; background:#fff; }
  .modulo.ativo { border-color:var(--azul2); background:#eaf2fb; color:var(--azul); }
  .licenca-info { font-size:13px; margin-top:4px; }
  .licenca-info button { padding:3px 10px; font-size:12px; margin-left:8px; background:transparent; border:1px solid #fff; color:#fff; }
  #codigoLicenca { width:100%; max-width:360px; padding:12px; border:1px solid var(--borda); border-radius:6px; font-size:20px; letter-spacing:2px; text-transform:uppercase; font-family:Consolas, monospace; }
  #cartaoLicenca { max-width:560px; margin:10px auto; text-align:center; }
  #cartaoLicenca h2 { margin-top:0; color:var(--azul); }
  #erroLicenca { margin-top:12px; text-align:left; }
  #boletim { padding:0; overflow:hidden; border-top:4px solid var(--azul); }
  .bol-cabecalho { padding:18px 22px 14px; border-bottom:3px double var(--azul); text-align:center; }
  .bol-cabecalho .bol-marca { font-size:12px; letter-spacing:3px; text-transform:uppercase; color:var(--azul2); font-weight:700; }
  .bol-cabecalho h2 { margin:4px 0 6px; font-family: Georgia, "Times New Roman", serif; font-size:28px; color:var(--azul); }
  .bol-cabecalho .bol-linha { display:flex; justify-content:space-between; gap:10px; flex-wrap:wrap; font-size:13px; color:#555; border-top:1px solid var(--borda); padding-top:8px; margin-top:8px; }
  .bol-cabecalho p { margin:8px 0 0; font-size:14px; color:#444; }
  .bol-corpo { padding:6px 22px 20px; }
  .bol-secao { margin-top:18px; }
  .bol-secao h3 { display:flex; align-items:center; gap:10px; margin:0 0 10px; font-size:17px; padding-bottom:6px; border-bottom:1px solid var(--borda); }
  .bol-secao h3 .contagem { font-size:12px; font-weight:600; color:#666; background:#eef1f5; border-radius:10px; padding:1px 8px; }
  .selo { display:inline-block; font-size:11px; font-weight:700; letter-spacing:.4px; text-transform:uppercase; padding:3px 9px; border-radius:12px; white-space:nowrap; }
  .selo.em_vigor { background:#e3f5e8; color:#1e7a3a; border:1px solid #a9dcba; }
  .selo.em_breve { background:#fff4d6; color:#8a5a00; border:1px solid #f0d58c; }
  .selo.tramitacao { background:#ece8fb; color:#4b3aa8; border:1px solid #c6bdf0; }
  .bol-grade { display:grid; grid-template-columns:repeat(auto-fill,minmax(280px,1fr)); gap:12px; }
  .noticia { border:1px solid var(--borda); border-left:5px solid #999; border-radius:8px; padding:12px 14px; background:#fff; }
  .noticia.em_vigor { border-left-color:#2e9d52; }
  .noticia.em_breve { border-left-color:#e0a100; }
  .noticia.tramitacao { border-left-color:#6a5acd; }
  .noticia .topo { display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:6px; }
  .noticia .area { font-size:12px; color:#666; font-weight:600; }
  .noticia h4 { margin:0 0 4px; font-size:15px; color:#1b2a3a; }
  .noticia .norma { font-size:13px; font-weight:700; color:var(--azul); }
  .noticia .vigencia { font-size:13px; color:#333; margin:4px 0 6px; }
  .noticia .vigencia b { color:#555; font-weight:600; }
  .noticia p { margin:0; font-size:14px; line-height:1.45; color:#333; }
  .bol-acoes { margin-top:12px; display:flex; justify-content:center; align-items:center; gap:10px; flex-wrap:wrap; }
  .bol-acoes button { background:#25d366; color:#fff; font-weight:600; }
  .bol-acoes button:hover { background:#1ebe5b; }
  .bol-aviso { font-size:13px; font-weight:600; color:#1e7a3a; opacity:0; transition:opacity .2s; }
  .bol-aviso.mostrar { opacity:1; }
  .noticia .copiar-materia { margin-top:8px; background:transparent; color:#666; border:1px solid var(--borda); border-radius:12px; padding:2px 9px; font-size:11px; }
  .noticia .copiar-materia:hover { background:#f1f4f8; color:var(--azul); }
  .bol-rodape { font-size:12px; color:#777; padding:0 22px 16px; }
  .btn-sugestao { background:#fff; color:var(--azul); font-weight:600; padding:8px 14px; font-size:14px; border:1px solid #fff; }
  .btn-sugestao:hover { background:#eaf2fb; }
  .modal-fundo { position:fixed; inset:0; background:rgba(0,0,0,.45); display:flex; align-items:center; justify-content:center; padding:16px; z-index:50; }
  .modal-caixa { background:#fff; border-radius:10px; padding:22px; width:100%; max-width:560px; box-shadow:0 8px 30px rgba(0,0,0,.25); }
  .modal-caixa h2 { margin:0 0 8px; color:var(--azul); font-size:20px; }
  .modal-caixa p { margin:0 0 12px; font-size:15px; line-height:1.45; }
  #textoSugestao { min-height:140px; }
  .sug-ok { background:#e3f5e8; border:1px solid #a9dcba; color:#1e7a3a; padding:10px 12px; border-radius:6px; font-size:14px; margin-top:12px; }
  .modal-caixa .erro { margin-top:12px; }
  footer { text-align:center; font-size:12px; color:#777; margin:20px 0; }
</style>
</head>
<body>
<header>
  <h1>Clip Digital</h1>
  <button type="button" id="btnSugestao" class="btn-sugestao">💡 Sugerir melhoria</button>
  <div class="info">
    Regras 2027: versão <span id="versao">...</span> (<span id="data">...</span>)<br>
    Modelo: <span id="modelo">...</span>
    <div class="licenca-info" id="licencaInfo" style="display:none">
      Licença: <b id="licencaCliente"></b> <span id="licencaCota"></span>
      <button type="button" id="trocarLicenca">Trocar licença</button>
    </div>
  </div>
</header>

<div class="modal-fundo" id="modalSugestao" style="display:none" role="dialog" aria-modal="true" aria-labelledby="tituloSugestao">
  <div class="modal-caixa">
    <h2 id="tituloSugestao">💡 Sugerir melhoria</h2>
    <p>O que você acha que pode melhorar neste programa? Conte sua ideia ou o que sentiu falta no dia a dia.</p>
    <textarea id="textoSugestao" maxlength="4000" placeholder="Escreva aqui a sua sugestão..."></textarea>
    <div class="linha">
      <button type="button" id="enviarSugestao">Enviar sugestão</button>
      <button type="button" class="secundario" id="copiarSugestaoZap">Copiar para WhatsApp</button>
      <button type="button" class="secundario" id="fecharSugestao">Fechar</button>
    </div>
    <div id="sugestaoOk" class="sug-ok" style="display:none" role="status"></div>
    <div id="sugestaoErro" class="erro" style="display:none"></div>
  </div>
</div>
<main>
  <section class="cartao" id="cartaoLicenca" style="display:none">
    <h2>Ativação do sistema</h2>
    <p>Digite o <b>código de licença</b> que você recebeu para liberar os módulos.</p>
    <div class="linha" style="justify-content:center">
      <input type="text" id="codigoLicenca" placeholder="CONT-XXXX-XXXX-XXXX" autocomplete="off" spellcheck="false">
    </div>
    <div class="linha" style="justify-content:center">
      <button type="button" id="ativarLicenca">Ativar</button>
    </div>
    <div id="erroLicenca" class="erro" style="display:none"></div>
    <p class="meta" style="margin-top:12px">A licença fica vinculada a este computador na primeira ativação.</p>
  </section>

  <div id="avisoChave" class="aviso" style="display:none">
    Servidor Clip Digital não configurado. Insira sua chave de licença para continuar.
  </div>

  <div id="areaSistema" style="display:contents">
  <section class="cartao">
    <label>Módulo</label>
    <div class="modulos" id="modulos"></div>
  </section>

  <section class="cartao" id="boletim" style="display:none">
    <div class="bol-cabecalho">
      <div class="bol-marca">Clip Digital · Boletim informativo</div>
      <h2>Atualizações Diárias</h2>
      <div class="bol-linha">
        <span>Base atualizada em <b id="bolData">-</b></span>
        <span>Regras versão <b id="bolVersao">-</b></span>
        <span><b id="bolTotal">0</b> novidades</span>
      </div>
      <p id="bolDescricao"></p>
      <div class="bol-acoes">
        <button type="button" id="copiarBoletim">Copiar para WhatsApp</button>
        <span class="bol-aviso" id="avisoCopia" role="status"></span>
      </div>
    </div>
    <div class="bol-corpo" id="bolCorpo"></div>
    <div class="bol-rodape">Conteúdo de apoio. Confirme na legislação oficial antes de aplicar em casos concretos; toda conclusão deve ser revisada pela contadora responsável.</div>
  </section>

  <section class="cartao">
    <label for="pergunta">Pergunta ou descrição do caso</label>
    <textarea id="pergunta" placeholder="Ex.: Cliente MEI faturou R$ 97 mil até outubro, parte por PIX no CPF. Ainda está dentro do teto?"></textarea>
    <div class="linha">
      <label for="arquivo" style="margin:0">Arquivo local (XML de NF-e, CSV, TXT, JSON):</label>
      <input type="file" id="arquivo" accept=".xml,.csv,.txt,.json">
      <span class="arquivo" id="nomeArquivo">Nenhum arquivo carregado</span>
      <button class="secundario" id="limparArquivo" type="button">Remover arquivo</button>
    </div>
    <div class="linha">
      <button id="consultar" type="button">Consultar</button>
      <button class="secundario" id="atualizar" type="button">Verificar atualização agora</button>
      <span id="statusAtualizacao" class="meta" style="margin:0"></span>
    </div>
    <p class="meta" style="margin-top:10px">O arquivo é lido apenas neste computador e só é enviado junto com a consulta quando você clica em <b>Consultar</b>.</p>
  </section>

  <section class="cartao" id="areaResultado" style="display:none">
    <div id="erro" class="erro" style="display:none"></div>
    <div id="meta" class="meta"></div>
    <div id="resposta"></div>
  </section>
  </div>
</main>
<footer>Os dados dos clientes permanecem neste computador; somente o conteúdo da consulta é processado pelo servidor Clip Digital.</footer>

<script>
let modulo = "mei";
let arquivoNome = "";
let arquivoConteudo = "";

let modoLicenca = false;
let boletim = null;
const PLACEHOLDER_PADRAO = "Ex.: Cliente MEI faturou R$ 97 mil até outubro, parte por PIX no CPF. Ainda está dentro do teto?";
const PLACEHOLDER_BOLETIM = "Ex.: O que mudou esta semana no MEI, no IRPF ou na Reforma Tributária?";

function escapar(t) {
  return String(t ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}

function desenharBoletim() {
  const corpo = document.getElementById("bolCorpo");
  if (!boletim) { corpo.innerHTML = "<p class='meta'>Boletim ainda não disponível.</p>"; return; }
  document.getElementById("bolData").textContent = boletim.atualizado_em || "-";
  document.getElementById("bolVersao").textContent = boletim.versao || "-";
  document.getElementById("bolTotal").textContent = boletim.total ?? 0;
  document.getElementById("bolDescricao").textContent = boletim.descricao || "";
  let html = "";
  (boletim.secoes || []).forEach(sec => {
    html += '<div class="bol-secao"><h3><span class="selo ' + escapar(sec.status) + '">' + escapar(sec.rotulo) + '</span><span class="contagem">' + sec.itens.length + '</span></h3>';
    if (!sec.itens.length) {
      html += '<p class="meta">Nenhuma novidade nesta situação no momento.</p></div>';
      return;
    }
    html += '<div class="bol-grade">';
    sec.itens.forEach((n, i) => {
      html += '<article class="noticia ' + escapar(sec.status) + '">' +
        '<div class="topo"><span class="selo ' + escapar(sec.status) + '">' + escapar(n.status_rotulo || sec.rotulo) + '</span><span class="area">' + escapar(n.area || '') + '</span></div>' +
        '<h4>' + escapar(n.tema || '') + '</h4>' +
        '<div class="norma">' + escapar(n.norma || '') + '</div>' +
        '<div class="vigencia"><b>Vigência:</b> ' + escapar(n.vigencia || '-') + '</div>' +
        '<p>' + escapar(n.resumo || '') + '</p>' +
        '<button type="button" class="copiar-materia" onclick="copiarMateriaZap(' + (boletim.secoes.indexOf(sec)) + ',' + i + ')">Copiar para WhatsApp</button></article>';
    });
    html += '</div></div>';
  });
  corpo.innerHTML = html;
}

let temporizadorAviso = null;
function avisarCopia(texto) {
  const aviso = document.getElementById("avisoCopia");
  aviso.textContent = texto;
  aviso.classList.add("mostrar");
  clearTimeout(temporizadorAviso);
  temporizadorAviso = setTimeout(() => aviso.classList.remove("mostrar"), 2500);
}

async function copiarTexto(texto) {
  try {
    if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(texto); return true; }
  } catch (e) { /* tenta o modo alternativo */ }
  try {
    const area = document.createElement("textarea");
    area.value = texto; area.style.position = "fixed"; area.style.opacity = "0";
    document.body.appendChild(area); area.focus(); area.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(area);
    return ok;
  } catch (e) { return false; }
}

function dataBR(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ""));
  return m ? m[3] + "/" + m[2] + "/" + m[1] : String(iso || "-");
}

function textoMateriaZap(n, rotulo) {
  return "• *" + (n.tema || "") + "* (" + (n.norma || "") + ")\n" +
    "   Status: " + (n.status_rotulo || rotulo || "") + "\n" +
    "   Vigência: " + (n.vigencia || "-") + "\n" +
    (n.resumo ? "   " + n.resumo + "\n" : "");
}

function textoBoletimZap() {
  if (!boletim) return "";
  let t = "*📰 Boletim Clip Digital – Atualizações Diárias*\n";
  t += "_Base atualizada em " + dataBR(boletim.atualizado_em) + " · Regras versão " + (boletim.versao || "-") + "_\n";
  (boletim.secoes || []).forEach(sec => {
    if (!sec.itens.length) return;
    t += "\n*" + sec.rotulo.toUpperCase() + "*\n";
    sec.itens.forEach(n => { t += textoMateriaZap(n, sec.rotulo); });
  });
  t += "\n_Boletim Clip Digital_";
  return t;
}

async function copiarBoletimZap() {
  const ok = await copiarTexto(textoBoletimZap());
  avisarCopia(ok ? "Copiado para o WhatsApp!" : "Não foi possível copiar automaticamente.");
}

async function copiarMateriaZap(secao, indice) {
  const sec = (boletim && boletim.secoes || [])[secao];
  const n = sec && sec.itens[indice];
  if (!n) return;
  const texto = "*📰 Boletim Clip Digital – Atualizações Diárias*\n\n" + textoMateriaZap(n, sec.rotulo) + "\n_Boletim Clip Digital_";
  const ok = await copiarTexto(texto);
  avisarCopia(ok ? "Copiado para o WhatsApp!" : "Não foi possível copiar automaticamente.");
}

function aoTrocarModulo() {
  const ehBoletim = modulo === "atualizacoes_diarias";
  document.getElementById("boletim").style.display = ehBoletim ? "block" : "none";
  document.getElementById("pergunta").placeholder = ehBoletim ? PLACEHOLDER_BOLETIM : PLACEHOLDER_PADRAO;
  if (ehBoletim) desenharBoletim();
}

function mostrarLicenca(lic) {
  const cartao = document.getElementById("cartaoLicenca");
  const sistema = document.getElementById("areaSistema");
  const infoLic = document.getElementById("licencaInfo");
  if (!modoLicenca) {
    cartao.style.display = "none"; sistema.style.display = "contents"; infoLic.style.display = "none";
    return;
  }
  if (lic && lic.autenticado) {
    cartao.style.display = "none"; sistema.style.display = "contents"; infoLic.style.display = "block";
    document.getElementById("licencaCliente").textContent = lic.nome_cliente || "";
    const restantes = lic.consultas_restantes;
    document.getElementById("licencaCota").textContent =
      (restantes === undefined || restantes === null) ? "" :
      "| Consultas restantes no mês: " + restantes + " de " + (lic.limite_consultas_mes ?? "?");
  } else {
    cartao.style.display = "block"; sistema.style.display = "none"; infoLic.style.display = "none";
    const erro = document.getElementById("erroLicenca");
    if (lic && lic.erro) { erro.style.display = "block"; erro.textContent = lic.erro; }
    else { erro.style.display = "none"; }
  }
}

async function atualizarCota() {
  if (!modoLicenca) return;
  try {
    const r = await fetch("/api/licenca/status");
    mostrarLicenca(await r.json());
  } catch (e) { /* mantém o que está na tela */ }
}

async function carregarInfo() {
  const r = await fetch("/api/info");
  const info = await r.json();
  document.getElementById("versao").textContent = info.versao_regras;
  document.getElementById("data").textContent = info.atualizado_em || "-";
  document.getElementById("modelo").textContent = "Clip Digital";
  modoLicenca = !!info.modo_licenca;
  mostrarLicenca(info.licenca);
  if (info.boletim) { boletim = info.boletim; if (modulo === "atualizacoes_diarias") desenharBoletim(); }
  if (!info.chave_configurada) document.getElementById("avisoChave").style.display = "block";
  const cont = document.getElementById("modulos");
  if (cont.childElementCount) return;
  cont.innerHTML = "";
  info.modulos.forEach(m => {
    const d = document.createElement("div");
    d.className = "modulo" + (m.id === modulo ? " ativo" : "");
    d.textContent = m.nome;
    d.onclick = () => { modulo = m.id; document.querySelectorAll(".modulo").forEach(x => x.classList.remove("ativo")); d.classList.add("ativo"); aoTrocarModulo(); };
    cont.appendChild(d);
  });
}

document.getElementById("arquivo").addEventListener("change", (ev) => {
  const f = ev.target.files[0];
  if (!f) return;
  const leitor = new FileReader();
  leitor.onload = () => { arquivoNome = f.name; arquivoConteudo = String(leitor.result || ""); document.getElementById("nomeArquivo").textContent = f.name + " (" + arquivoConteudo.length + " caracteres)"; };
  leitor.onerror = () => { alert("Não foi possível ler o arquivo."); };
  leitor.readAsText(f, "utf-8");
});

document.getElementById("limparArquivo").onclick = () => {
  arquivoNome = ""; arquivoConteudo = "";
  document.getElementById("arquivo").value = "";
  document.getElementById("nomeArquivo").textContent = "Nenhum arquivo carregado";
};

document.getElementById("consultar").onclick = async () => {
  const botao = document.getElementById("consultar");
  const area = document.getElementById("areaResultado");
  const erro = document.getElementById("erro");
  const resp = document.getElementById("resposta");
  const meta = document.getElementById("meta");
  area.style.display = "block"; erro.style.display = "none"; resp.textContent = ""; meta.textContent = "Consultando o servidor Clip Digital, aguarde...";
  area.scrollIntoView({behavior: "smooth", block: "nearest"});
  botao.disabled = true;
  try {
    const r = await fetch("/api/consultar", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({modulo: modulo, pergunta: document.getElementById("pergunta").value, arquivo_nome: arquivoNome, arquivo_conteudo: arquivoConteudo})
    });
    const dados = await r.json();
    if (!r.ok || dados.erro) {
      meta.textContent = ""; erro.style.display = "block"; erro.textContent = dados.erro || ("Erro " + r.status);
    } else {
      const t = dados.tokens || {};
      meta.textContent = "Modelo: Clip Digital | Regras versão " + dados.versao_regras +
        " | Tokens: entrada " + (t.entrada ?? "?") + ", saída " + (t.saida ?? "?") + ", total " + (t.total ?? "?");
      resp.textContent = dados.resposta;
      if (dados.consultas_restantes !== undefined) {
        meta.textContent += " | Consultas restantes no mês: " + dados.consultas_restantes;
      }
    }
    if (dados.precisa_licenca) { await carregarInfo(); }
    else { await atualizarCota(); }
  } catch (e) {
    meta.textContent = ""; erro.style.display = "block"; erro.textContent = "Falha ao falar com o sistema local: " + e;
  }
  botao.disabled = false;
  area.scrollIntoView({behavior: "smooth", block: "nearest"});
};

async function ativarLicenca() {
  const botao = document.getElementById("ativarLicenca");
  const erro = document.getElementById("erroLicenca");
  const codigo = document.getElementById("codigoLicenca").value;
  erro.style.display = "none";
  botao.disabled = true;
  try {
    const r = await fetch("/api/licenca/ativar", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({chave_licenca: codigo})
    });
    const dados = await r.json();
    if (!r.ok || !dados.autenticado) {
      erro.style.display = "block"; erro.textContent = dados.erro || ("Erro " + r.status);
    } else {
      document.getElementById("codigoLicenca").value = "";
      mostrarLicenca(dados);
      await carregarInfo();
    }
  } catch (e) {
    erro.style.display = "block"; erro.textContent = "Falha ao falar com o sistema local: " + e;
  }
  botao.disabled = false;
}

document.getElementById("ativarLicenca").onclick = ativarLicenca;
document.getElementById("codigoLicenca").addEventListener("keydown", (ev) => { if (ev.key === "Enter") ativarLicenca(); });

document.getElementById("trocarLicenca").onclick = async () => {
  if (!confirm("Deseja sair desta licença e informar outro código?")) return;
  try { await fetch("/api/licenca/trocar", {method: "POST"}); } catch (e) { /* segue */ }
  modoLicenca = true;
  mostrarLicenca({autenticado: false});
  document.getElementById("areaResultado").style.display = "none";
  document.getElementById("codigoLicenca").focus();
};

document.getElementById("atualizar").onclick = async () => {
  const botao = document.getElementById("atualizar");
  const st = document.getElementById("statusAtualizacao");
  botao.disabled = true; st.textContent = "Verificando...";
  try {
    const r = await fetch("/api/atualizar", {method: "POST"});
    const dados = await r.json();
    st.textContent = dados.mensagem || "Verificação concluída.";
    await carregarInfo();
  } catch (e) {
    st.textContent = "Não foi possível verificar a atualização: " + e;
  }
  botao.disabled = false;
};

document.getElementById("copiarBoletim").onclick = copiarBoletimZap;

// ---------------------------------------------------------- sugestões de melhoria
function limparAvisosSugestao() {
  document.getElementById("sugestaoOk").style.display = "none";
  document.getElementById("sugestaoErro").style.display = "none";
}
function abrirSugestao() {
  limparAvisosSugestao();
  document.getElementById("modalSugestao").style.display = "flex";
  document.getElementById("textoSugestao").focus();
}
function fecharSugestao() {
  document.getElementById("modalSugestao").style.display = "none";
}
document.getElementById("btnSugestao").onclick = abrirSugestao;
document.getElementById("fecharSugestao").onclick = fecharSugestao;
document.getElementById("modalSugestao").addEventListener("click", (ev) => { if (ev.target.id === "modalSugestao") fecharSugestao(); });
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") fecharSugestao(); });

document.getElementById("enviarSugestao").onclick = async () => {
  const botao = document.getElementById("enviarSugestao");
  const ok = document.getElementById("sugestaoOk");
  const erro = document.getElementById("sugestaoErro");
  const texto = document.getElementById("textoSugestao").value.trim();
  limparAvisosSugestao();
  if (!texto) { erro.style.display = "block"; erro.textContent = "Escreva a sua sugestão antes de enviar."; return; }
  botao.disabled = true;
  try {
    const r = await fetch("/api/sugestoes", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({texto: texto, modulo: modulo})
    });
    const dados = await r.json();
    if (r.ok && dados.ok) {
      ok.style.display = "block";
      ok.textContent = dados.mensagem || "Sugestão enviada com sucesso! Obrigado por ajudar a melhorar o Clip Digital.";
      document.getElementById("textoSugestao").value = "";
    } else {
      erro.style.display = "block"; erro.textContent = dados.erro || ("Erro " + r.status);
    }
  } catch (e) {
    erro.style.display = "block"; erro.textContent = "Falha ao falar com o sistema local: " + e;
  }
  botao.disabled = false;
};

document.getElementById("copiarSugestaoZap").onclick = async () => {
  const ok = document.getElementById("sugestaoOk");
  const erro = document.getElementById("sugestaoErro");
  const texto = document.getElementById("textoSugestao").value.trim();
  limparAvisosSugestao();
  if (!texto) { erro.style.display = "block"; erro.textContent = "Escreva a sua sugestão antes de copiar."; return; }
  const copiou = await copiarTexto("*💡 Sugestão de melhoria – Clip Digital*\n\n" + texto);
  if (copiou) { ok.style.display = "block"; ok.textContent = "Sugestão copiada! Agora é só colar no WhatsApp."; }
  else { erro.style.display = "block"; erro.textContent = "Não foi possível copiar automaticamente. Selecione o texto e copie manualmente."; }
};

carregarInfo();
aoTrocarModulo();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------- sugestões

MSG_SUGESTAO_OK = "Sugestão enviada com sucesso! Obrigado por ajudar a melhorar o Clip Digital."
LIMITE_SUGESTAO = 4000


def enviar_sugestao(texto, modulo: str = "") -> tuple:
    """Encaminha a sugestão de melhoria ao servidor de licenças. Devolve (codigo_http, dict)."""
    texto = str(texto or "").strip()
    if not texto:
        return 400, {"ok": False, "erro": "Escreva a sua sugestão antes de enviar."}
    if len(texto) > LIMITE_SUGESTAO:
        return 400, {"ok": False, "erro": f"A sugestão é longa demais (máximo de {LIMITE_SUGESTAO} caracteres)."}
    cfg = obter_configuracao(exigir_chave=False)
    servidor = cfg["servidor_licencas_url"]
    if not servidor:
        try:
            from config import URL_LICENCAS_PADRAO
            servidor = URL_LICENCAS_PADRAO
        except ImportError:
            servidor = ""
    if not servidor:
        return 400, {"ok": False, "erro": (
            "O servidor de sugestões não está configurado neste computador. "
            "Use o botão \"Copiar para WhatsApp\" para enviar a sua sugestão."
        )}
    dados = {
        "chave_licenca": cfg["chave_licenca"],
        "machine_id": obter_machine_id(),
        "modulo": str(modulo or "").strip()[:80],
        "texto": texto,
    }
    url = servidor.rstrip("/") + "/api/sugestoes"
    req = urllib.request.Request(
        url,
        data=json.dumps(dados, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "User-Agent": "contabilidade-api-cliente/1.1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_LICENCA) as resp:
            codigo, corpo = resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as erro:
        try:
            corpo = json.loads(erro.read().decode("utf-8"))
            if not isinstance(corpo, dict):
                corpo = {}
        except (ValueError, OSError):
            corpo = {}
        codigo = erro.code
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as erro:
        return 502, {"ok": False, "erro": (
            f"Não foi possível enviar a sugestão agora ({erro}). Verifique a internet e tente novamente, "
            "ou use o botão \"Copiar para WhatsApp\"."
        )}
    if not isinstance(corpo, dict):
        corpo = {}
    if codigo == 200 and corpo.get("ok", True) and not corpo.get("erro"):
        return 200, {"ok": True, "mensagem": MSG_SUGESTAO_OK}
    motivo = corpo.get("erro") or f"O servidor respondeu com erro HTTP {codigo}."
    return (codigo if codigo >= 400 else 502), {"ok": False, "erro": motivo}


class Manipulador(BaseHTTPRequestHandler):
    server_version = "ContabilidadeLocal/1.0"

    def log_message(self, formato, *args):  # silencioso no console
        pass

    def _enviar(self, codigo: int, corpo: bytes, tipo: str) -> None:
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def _json(self, codigo: int, dados: dict) -> None:
        self._enviar(codigo, json.dumps(dados, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _ler_json(self) -> dict:
        tamanho = int(self.headers.get("Content-Length") or 0)
        if tamanho > LIMITE_CORPO:
            raise ValueError("Conteúdo enviado é grande demais.")
        if tamanho <= 0:
            return {}
        return json.loads(self.rfile.read(tamanho).decode("utf-8"))

    def do_GET(self):
        caminho = self.path.split("?")[0]
        if caminho in ("/", "/index.html"):
            self._enviar(200, PAGINA.encode("utf-8"), "text/html; charset=utf-8")
        elif caminho == "/api/info":
            self._json(200, info_sistema())
        elif caminho == "/api/saude":
            self._json(200, {"ok": True})
        elif caminho == "/api/licenca/status":
            self._json(200, estado_licenca(verificar_remoto=True))
        else:
            self._json(404, {"erro": "Não encontrado"})

    def do_POST(self):
        caminho = self.path.split("?")[0]
        if caminho == "/api/consultar":
            try:
                dados = self._ler_json()
            except (ValueError, json.JSONDecodeError) as erro:
                self._json(400, {"erro": f"Pedido inválido: {erro}"})
                return
            codigo, resposta = consultar(dados)
            self._json(codigo, resposta)
        elif caminho == "/api/licenca/ativar":
            try:
                dados = self._ler_json()
            except (ValueError, json.JSONDecodeError) as erro:
                self._json(400, {"erro": f"Pedido inválido: {erro}"})
                return
            if not obter_configuracao(exigir_chave=False)["modo_licenca"]:
                self._json(400, {"autenticado": False, "erro": "O modo licença não está ativado neste computador."})
                return
            codigo, resposta = verificar_licenca(dados.get("chave_licenca"))
            self._json(codigo, resposta)
        elif caminho == "/api/licenca/trocar":
            self._json(200, trocar_licenca())
        elif caminho == "/api/sugestoes":
            try:
                dados = self._ler_json()
            except (ValueError, json.JSONDecodeError) as erro:
                self._json(400, {"ok": False, "erro": f"Pedido inválido: {erro}"})
                return
            codigo, resposta = enviar_sugestao(dados.get("texto"), dados.get("modulo", ""))
            self._json(codigo, resposta)
        elif caminho == "/api/atualizar":
            try:
                resultado = atualizador.verificar()
            except Exception as erro:
                resultado = {"status": "erro", "mensagem": f"A verificação não pôde ser concluída ({erro})."}
            self._json(200, resultado)
        else:
            self._json(404, {"erro": "Não encontrado"})


def criar_servidor(porta: int) -> ThreadingHTTPServer:
    servidor = ThreadingHTTPServer((HOST, porta), Manipulador)
    servidor.daemon_threads = True
    return servidor


def verificar() -> int:
    """Testa inicialização e rotas sem abrir o navegador."""
    info = info_sistema()
    print(f"Regras: versão {info['versao_regras']} ({info['atualizado_em']}), Clip Digital")
    print(f"Módulos: {', '.join(m['nome'] for m in info['modulos'])}")
    try:
        servidor = criar_servidor(PORTA_PADRAO)
    except OSError:
        servidor = criar_servidor(0)  # porta ocupada: usa uma porta livre só para o teste
    porta = servidor.server_address[1]
    t = threading.Thread(target=servidor.serve_forever, daemon=True)
    t.start()
    ok = True
    try:
        base = f"http://{HOST}:{porta}"
        for caminho, esperado in (("/", b"<title>Clip Digital</title>"), ("/api/info", b"versao_regras"), ("/api/saude", b"ok")):
            with urllib.request.urlopen(base + caminho, timeout=10) as r:
                corpo = r.read()
                if r.status != 200 or esperado not in corpo:
                    ok = False
                    print(f"FALHA em GET {caminho}")
                else:
                    print(f"OK GET {caminho}")
        req = urllib.request.Request(base + "/api/atualizar", data=b"{}", method="POST")
        with urllib.request.urlopen(req, timeout=60) as r:
            print(f"OK POST /api/atualizar -> {json.loads(r.read().decode('utf-8')).get('status')}")
        # Consulta sem pergunta deve ser recusada (não chama a API)
        req = urllib.request.Request(
            base + "/api/consultar", data=json.dumps({"modulo": "mei", "pergunta": ""}).encode(),
            method="POST", headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=10)
            ok = False
            print("FALHA: consulta vazia deveria ser recusada")
        except urllib.error.HTTPError as erro:
            print(f"OK POST /api/consultar vazio recusado ({erro.code})")
    finally:
        servidor.shutdown()
        servidor.server_close()
    fechamento_limpo = "</" + "script>"
    if fechamento_limpo in PAGINA and ("<" + chr(92) + "/script>") not in PAGINA:
        print("OK tag de fechamento do script limpa na página")
    else:
        ok = False
        print("FALHA: tag de fechamento do script incorreta")
    if 'id="cartaoLicenca"' in PAGINA and "Trocar licença" in PAGINA:
        print("OK cartão de ativação por licença presente na página")
    else:
        ok = False
        print("FALHA: cartão de ativação ausente")
    if 'id="btnSugestao"' in PAGINA and 'id="modalSugestao"' in PAGINA and "Copiar para WhatsApp</button>" in PAGINA \
            and "O que você acha que pode melhorar neste programa?" in PAGINA:
        print("OK botão e janela 'Sugerir melhoria' presentes na página")
    else:
        ok = False
        print("FALHA: botão/janela 'Sugerir melhoria' ausente")
    cfg = obter_configuracao(exigir_chave=False)
    print("Modo: " + ("licença (servidor de licenças configurado)" if cfg["modo_licenca"] else "direto (sem servidor de licenças)"))
    print(f"Identificador deste computador (machine_id): {obter_machine_id()[:12]}...")
    print("Verificação concluída com sucesso." if ok else "Verificação encontrou problemas.")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Interface web local do sistema de contabilidade.")
    parser.add_argument("--check", action="store_true", help="Testa inicialização e rotas sem abrir o navegador e sai.")
    parser.add_argument("--sem-navegador", action="store_true", help="Não abre o navegador automaticamente.")
    parser.add_argument("--porta", type=int, default=PORTA_PADRAO)
    args = parser.parse_args()

    if args.check:
        return verificar()

    url = f"http://{HOST}:{args.porta}"
    try:
        servidor = criar_servidor(args.porta)
    except OSError as erro:
        try:
            with urllib.request.urlopen(url + "/api/saude", timeout=2) as resp:
                if resp.status == 200:
                    print(f"O sistema já está aberto em {url}. Abrindo no navegador...")
                    if not args.sem_navegador:
                        webbrowser.open(url)
                    return 0
        except Exception:
            pass
        print(f"Não foi possível iniciar na porta {args.porta}: {erro}")
        print("Talvez o sistema já esteja aberto. Feche a outra janela ou use --porta 8766.")
        return 1

    print("=" * 60)
    print("  Clip Digital")
    print(f"  Aberto em {url}")
    print("  Para encerrar, feche esta janela ou pressione Ctrl+C.")
    print("=" * 60)
    if not args.sem_navegador:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nSistema encerrado.")
    finally:
        servidor.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
