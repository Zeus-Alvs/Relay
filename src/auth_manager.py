import logging
import os
import secrets
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Dict, Optional, Tuple

import requests
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# Carrega config/.env de forma consistente (dev e PyInstaller frozen)
if getattr(sys, "frozen", False):
    _BASE_DIR = os.path.dirname(sys.executable)
else:
    _BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _carregar_env() -> None:
    """
    Carrega config/.env (e fallback .env na raiz) tratando BOM UTF-8 (utf-8-sig)
    e arquivos UTF-16 salvos pelo Bloco de Notas / PowerShell no Windows.
    """
    candidatos = [
        os.path.join(_BASE_DIR, "config", ".env"),
        os.path.join(_BASE_DIR, ".env"),
        os.path.join(os.getcwd(), "config", ".env"),
    ]
    for caminho in candidatos:
        if not os.path.isfile(caminho):
            continue
        carregou = False
        for enc in ("utf-8-sig", "utf-16", "latin-1"):
            try:
                load_dotenv(dotenv_path=caminho, encoding=enc, override=True)
                carregou = True
                break
            except (UnicodeDecodeError, UnicodeError):
                continue
        if carregou:
            break

    # Sanitiza chaves que eventualmente tenham BOM ou espaços residuais
    for k, v in list(os.environ.items()):
        k_limpa = k.lstrip("\ufeff").strip()
        if k_limpa != k and k_limpa not in os.environ:
            os.environ[k_limpa] = v


_carregar_env()

# Variáveis de configuração (preencher no config/.env)
FIREBASE_WEB_API_KEY = (os.getenv("FIREBASE_WEB_API_KEY") or "").strip()
GOOGLE_CLIENT_ID = (os.getenv("GOOGLE_CLIENT_ID") or "").strip()
GOOGLE_CLIENT_SECRET = (os.getenv("GOOGLE_CLIENT_SECRET") or "").strip()
DB_URL_RAW = (os.getenv("DB_URL") or "").strip()

IDENTITY_TOOLKIT_BASE = "https://identitytoolkit.googleapis.com/v1"
SECURE_TOKEN_URL = "https://securetoken.googleapis.com/v1/token"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"

ERROS_FIREBASE_PT = {
    "INVALID_LOGIN_CREDENTIALS": "E-mail ou senha incorretos.",
    "EMAIL_NOT_FOUND": "Nenhuma conta encontrada com este e-mail.",
    "INVALID_PASSWORD": "Senha incorreta.",
    "INVALID_EMAIL": "Formato de e-mail inválido.",
    "USER_DISABLED": "Esta conta foi desativada.",
    "TOO_MANY_ATTEMPTS_TRY_LATER": "Muitas tentativas. Aguarde alguns minutos e tente novamente.",
    "EMAIL_EXISTS": "Este e-mail já está cadastrado.",
    "WEAK_PASSWORD": "A senha deve ter pelo menos 6 caracteres.",
    "OPERATION_NOT_ALLOWED": "Login por e-mail/senha não está habilitado no Firebase.",
    "MISSING_PASSWORD": "Informe a senha.",
    "MISSING_EMAIL": "Informe o e-mail.",
    "TOKEN_EXPIRED": "Sua sessão expirou. Faça login novamente.",
    "USER_NOT_FOUND": "Conta não encontrada. Faça login novamente.",
    "INVALID_REFRESH_TOKEN": "Sessão inválida. Faça login novamente.",
}

_session_lock = threading.Lock()
_refresh_lock = threading.Lock()
_sessao: Dict[str, Any] = {
    "id_token": "",
    "refresh_token": "",
    "uid": "",
    "email": "",
    "nome": "",
    "expires_at": 0.0,
}


def get_api_key() -> str:
    """Retorna a FIREBASE_WEB_API_KEY configurada."""
    val = (FIREBASE_WEB_API_KEY or os.getenv("FIREBASE_WEB_API_KEY") or "").strip().strip('"').strip("'")
    if not val:
        _carregar_env()
        val = (os.getenv("FIREBASE_WEB_API_KEY") or "").strip().strip('"').strip("'")
    return val


def get_google_oauth_config() -> Tuple[str, str]:
    """Retorna (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET) configurados."""
    cid = (GOOGLE_CLIENT_ID or os.getenv("GOOGLE_CLIENT_ID") or "").strip().strip('"').strip("'")
    csec = (GOOGLE_CLIENT_SECRET or os.getenv("GOOGLE_CLIENT_SECRET") or "").strip().strip('"').strip("'")
    if not cid or not csec:
        _carregar_env()
        cid = (os.getenv("GOOGLE_CLIENT_ID") or "").strip().strip('"').strip("'")
        csec = (os.getenv("GOOGLE_CLIENT_SECRET") or "").strip().strip('"').strip("'")
    return cid, csec


def get_db_base_url(db_url: Optional[str] = None) -> str:
    """Normaliza a URL raiz do Realtime Database sem sufixos .json."""
    raw = (db_url or DB_URL_RAW or os.getenv("DB_URL") or "").strip().strip('"').strip("'")
    if not raw:
        _carregar_env()
        raw = (os.getenv("DB_URL") or "").strip().strip('"').strip("'")
    if not raw:
        return ""
    return raw.split("/estado_cluster")[0].split("/cluster")[0].split(".json")[0].rstrip("/")


def _traduzir_erro_firebase(resp_json: Any, fallback: str = "Falha na autenticação.") -> str:
    if not isinstance(resp_json, dict):
        return fallback
    err_obj = resp_json.get("error") or {}
    raw_msg = str(err_obj.get("message") or "").strip()
    if not raw_msg:
        return fallback
    codigo = raw_msg.split(":")[0].strip().upper()
    if codigo in ERROS_FIREBASE_PT:
        return ERROS_FIREBASE_PT[codigo]
    for chave, texto in ERROS_FIREBASE_PT.items():
        if chave in raw_msg.upper():
            return texto
    return f"Erro do Firebase Auth: {raw_msg}"


def definir_sessao(
    id_token: str,
    refresh_token: str,
    uid: str,
    email: str = "",
    nome: str = "",
    expires_in: int = 3600,
) -> None:
    with _session_lock:
        _sessao["id_token"] = id_token or ""
        _sessao["refresh_token"] = refresh_token or ""
        _sessao["uid"] = uid or ""
        if email:
            _sessao["email"] = email
        if nome:
            _sessao["nome"] = nome
        _sessao["expires_at"] = time.time() + max(60, int(expires_in or 3600)) - 30


def obter_sessao() -> Dict[str, Any]:
    with _session_lock:
        return dict(_sessao)


def obter_id_token() -> str:
    with _session_lock:
        return str(_sessao.get("id_token") or "")


def obter_uid_atual() -> str:
    with _session_lock:
        return str(_sessao.get("uid") or "")


def limpar_sessao() -> None:
    with _session_lock:
        _sessao.update(
            {
                "id_token": "",
                "refresh_token": "",
                "uid": "",
                "email": "",
                "nome": "",
                "expires_at": 0.0,
            }
        )


def login_email_senha(email: str, senha: str) -> Tuple[bool, Dict[str, Any], str]:
    """
    Autentica no Firebase Auth via REST API (signInWithPassword).
    Retorna (sucesso, dados_sessao, mensagem_erro).
    """
    api_key = get_api_key()
    if not api_key:
        return False, {}, "FIREBASE_WEB_API_KEY não configurada no config/.env."

    url = f"{IDENTITY_TOOLKIT_BASE}/accounts:signInWithPassword"
    payload = {
        "email": (email or "").strip(),
        "password": senha or "",
        "returnSecureToken": True,
    }
    try:
        resp = requests.post(url, params={"key": api_key}, json=payload, timeout=10.0)
        data = resp.json() if resp.content else {}
        if resp.status_code != 200:
            return False, {}, _traduzir_erro_firebase(data, "E-mail ou senha inválidos.")

        definir_sessao(
            id_token=data.get("idToken", ""),
            refresh_token=data.get("refreshToken", ""),
            uid=data.get("localId", ""),
            email=data.get("email", payload["email"]),
            expires_in=int(data.get("expiresIn", 3600)),
        )
        return True, obter_sessao(), ""
    except requests.RequestException as e:
        logger.error(f"Falha de rede no login Firebase Auth: {e}")
        return False, {}, "Erro de conexão com a internet."


def cadastrar_email_senha(email: str, senha: str) -> Tuple[bool, Dict[str, Any], str]:
    """
    Cria conta no Firebase Auth via REST API (signUp).
    Retorna (sucesso, dados_sessao, mensagem_erro).
    """
    api_key = get_api_key()
    if not api_key:
        return False, {}, "FIREBASE_WEB_API_KEY não configurada no config/.env."

    url = f"{IDENTITY_TOOLKIT_BASE}/accounts:signUp"
    payload = {
        "email": (email or "").strip(),
        "password": senha or "",
        "returnSecureToken": True,
    }
    try:
        resp = requests.post(url, params={"key": api_key}, json=payload, timeout=10.0)
        data = resp.json() if resp.content else {}
        if resp.status_code != 200:
            return False, {}, _traduzir_erro_firebase(data, "Não foi possível criar a conta.")

        definir_sessao(
            id_token=data.get("idToken", ""),
            refresh_token=data.get("refreshToken", ""),
            uid=data.get("localId", ""),
            email=data.get("email", payload["email"]),
            expires_in=int(data.get("expiresIn", 3600)),
        )
        return True, obter_sessao(), ""
    except requests.RequestException as e:
        logger.error(f"Falha de rede no cadastro Firebase Auth: {e}")
        return False, {}, "Erro de conexão com a internet."


def renovar_token(refresh_token: Optional[str] = None) -> Tuple[bool, str]:
    """
    Renova o idToken expirado (1h) usando o refreshToken no Secure Token API.
    Thread-safe: evita múltiplas renovações simultâneas quando threads em background recebem 401.
    """
    api_key = get_api_key()
    if not api_key:
        return False, "FIREBASE_WEB_API_KEY não configurada."

    with _refresh_lock:
        rt = (refresh_token or obter_sessao().get("refresh_token") or "").strip()
        if not rt:
            return False, "Nenhum refreshToken disponível."

        payload = {
            "grant_type": "refresh_token",
            "refresh_token": rt,
        }
        try:
            resp = requests.post(
                SECURE_TOKEN_URL,
                params={"key": api_key},
                json=payload,
                timeout=10.0,
            )
            data = resp.json() if resp.content else {}
            if resp.status_code != 200:
                return False, _traduzir_erro_firebase(data, "Falha ao renovar sessão.")

            novo_id_token = data.get("id_token") or data.get("idToken") or ""
            novo_refresh = data.get("refresh_token") or data.get("refreshToken") or rt
            novo_uid = data.get("user_id") or obter_uid_atual()
            expires_in = int(data.get("expires_in", 3600))

            if not novo_id_token:
                return False, "Resposta de renovação sem id_token."

            definir_sessao(
                id_token=novo_id_token,
                refresh_token=novo_refresh,
                uid=novo_uid,
                expires_in=expires_in,
            )
            logger.info("idToken do Firebase Auth renovado automaticamente.")
            return True, novo_id_token
        except requests.RequestException as e:
            logger.error(f"Falha de rede ao renovar token Firebase Auth: {e}")
            return False, "Erro de conexão ao renovar sessão."


def enviar_recuperacao_senha(email: str) -> Tuple[bool, str]:
    """
    Envia e-mail de redefinição de senha via REST API (sendOobCode / PASSWORD_RESET).
    """
    api_key = get_api_key()
    if not api_key:
        return False, "FIREBASE_WEB_API_KEY não configurada no config/.env."

    email_limpo = (email or "").strip()
    if not email_limpo:
        return False, "Digite seu e-mail no campo acima para recuperar a senha."

    url = f"{IDENTITY_TOOLKIT_BASE}/accounts:sendOobCode"
    payload = {
        "requestType": "PASSWORD_RESET",
        "email": email_limpo,
    }
    try:
        resp = requests.post(url, params={"key": api_key}, json=payload, timeout=10.0)
        data = resp.json() if resp.content else {}
        if resp.status_code != 200:
            return False, _traduzir_erro_firebase(data, "Não foi possível enviar o e-mail de recuperação.")
        return True, "E-mail de recuperação enviado! Verifique sua caixa de entrada e spam."
    except requests.RequestException as e:
        logger.error(f"Falha de rede na recuperação de senha: {e}")
        return False, "Erro de conexão com a internet."


def rtdb_request(
    method: str,
    path: str,
    db_url: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    json: Any = None,
    timeout: float = 5.0,
) -> requests.Response:
    """
    Helper centralizado para TODAS as requisições ao Firebase Realtime Database.
    - Aceita path relativo (ex: '/servidores/ABC/cluster.json') ou URL completa.
    - Sempre anexa '?auth={idToken}'.
    - Se receber HTTP 401 Unauthorized, renova o token automaticamente uma vez e refaz a requisição.
    """
    if path.startswith("http://") or path.startswith("https://"):
        url = path
    else:
        base = get_db_base_url(db_url)
        if not base:
            raise ValueError("DB_URL não configurada no config/.env.")
        rel = path if path.startswith("/") else f"/{path}"
        if not rel.endswith(".json"):
            rel += ".json"
        url = f"{base}{rel}"

    def _executar(token: str) -> requests.Response:
        req_params = dict(params or {})
        if token:
            req_params["auth"] = token
        return requests.request(
            method=method.upper(),
            url=url,
            params=req_params,
            headers=headers,
            json=json,
            timeout=timeout,
        )

    token_atual = obter_id_token()
    resp = _executar(token_atual)

    if resp.status_code == 401:
        ok_refresh, novo_token = renovar_token()
        if ok_refresh and novo_token:
            resp = _executar(novo_token)

    return resp


def _html_retorno_oauth(sucesso: bool, mensagem: str) -> bytes:
    cor_borda = "#2e7d32" if sucesso else "#b91c1c"
    titulo = "Login concluído!" if sucesso else "Não foi possível concluir o login"
    html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8" />
  <title>Relay — Autenticação Google</title>
  <style>
    body {{
      margin: 0; font-family: 'Segoe UI', system-ui, sans-serif;
      background: #121215; color: #f4f4f5;
      display: flex; align-items: center; justify-content: center;
      min-height: 100vh;
    }}
    .card {{
      background: #1c1c21; border: 1px solid #2e2e36;
      border-top: 4px solid {cor_borda}; border-radius: 10px;
      padding: 32px 36px; max-width: 420px; text-align: center;
    }}
    h1 {{ margin: 0 0 12px; font-size: 20px; color: #ffffff; }}
    p {{ margin: 0; font-size: 14px; color: #a1a1aa; line-height: 1.5; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>{titulo}</h1>
    <p>{mensagem}</p>
  </div>
</body>
</html>"""
    return html.encode("utf-8")


def _aguardar_callback_oauth_google(
    client_id: str,
    timeout_segundos: int = 120,
) -> Tuple[bool, str, str, str]:
    """
    Sobe um HTTPServer temporário em 127.0.0.1:0, abre a autorização do Google
    no navegador padrão e aguarda o callback com validação de state.
    Retorna (sucesso, code, redirect_uri, erro).
    """
    state_esperado = secrets.token_urlsafe(16)
    resultado = {"done": False, "code": "", "erro": ""}

    class _OAuthCallbackHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Silencia logs ruidosos de stdout do BaseHTTPRequestHandler
            return

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            # Ignora requisições auxiliares do navegador (ex: /favicon.ico)
            if parsed.path not in ("/", ""):
                self.send_response(404)
                self.end_headers()
                return

            qs = urllib.parse.parse_qs(parsed.query)
            erro_oauth = (qs.get("error") or [""])[0]
            state_recebido = (qs.get("state") or [""])[0]
            code_recebido = (qs.get("code") or [""])[0]

            if erro_oauth:
                resultado["erro"] = "Autorização cancelada ou recusada no Google."
                resultado["done"] = True
                corpo = _html_retorno_oauth(False, "A autorização foi cancelada. Você pode fechar esta aba.")
                self.send_response(200)
            elif state_recebido != state_esperado:
                resultado["erro"] = "Falha de segurança (state inválido no retorno OAuth)."
                resultado["done"] = True
                corpo = _html_retorno_oauth(False, "Estado de segurança inválido. Tente novamente no Relay.")
                self.send_response(400)
            elif not code_recebido:
                resultado["erro"] = "Código de autorização não recebido do Google."
                resultado["done"] = True
                corpo = _html_retorno_oauth(False, "Código de autorização ausente. Tente novamente no Relay.")
                self.send_response(400)
            else:
                resultado["code"] = code_recebido
                resultado["done"] = True
                corpo = _html_retorno_oauth(
                    True,
                    "Login concluído! Você já pode fechar esta aba e voltar para o Relay.",
                )
                self.send_response(200)

            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

    try:
        server = HTTPServer(("127.0.0.1", 0), _OAuthCallbackHandler)
    except OSError as e:
        return False, "", "", f"Não foi possível iniciar o servidor local OAuth: {e}"

    porta = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{porta}"
    server.timeout = 1.0

    params_auth = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state_esperado,
        "prompt": "select_account",
    }
    url_auth = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params_auth)}"

    try:
        webbrowser.open(url_auth)
        inicio = time.monotonic()
        while not resultado["done"]:
            if time.monotonic() - inicio >= timeout_segundos:
                return False, "", redirect_uri, "Tempo limite excedido aguardando o login no navegador (2 min)."
            server.handle_request()
    finally:
        try:
            server.server_close()
        except Exception:
            pass

    if resultado["erro"]:
        return False, "", redirect_uri, resultado["erro"]
    return True, resultado["code"], redirect_uri, ""


def autenticar_google_no_firebase(
    code: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
    api_key: str,
) -> Tuple[bool, Dict[str, Any], str]:
    """
    Troca o authorization code pelo id_token do Google e autentica no Firebase Auth
    via accounts:signInWithIdp.
    """
    # 1. Troca code -> id_token do Google
    try:
        resp_google = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=10.0,
        )
        dados_google = resp_google.json() if resp_google.content else {}
        if resp_google.status_code != 200 or not dados_google.get("id_token"):
            err_desc = dados_google.get("error_description") or dados_google.get("error") or "Falha ao obter token do Google."
            return False, {}, f"Erro OAuth Google: {err_desc}"
        google_id_token = dados_google["id_token"]
    except requests.RequestException as e:
        logger.error(f"Falha de rede na troca de token do Google: {e}")
        return False, {}, "Erro de conexão ao validar login com o Google."

    # 2. Autentica no Firebase Auth via signInWithIdp
    try:
        url_idp = f"{IDENTITY_TOOLKIT_BASE}/accounts:signInWithIdp"
        payload_idp = {
            "postBody": f"id_token={google_id_token}&providerId=google.com",
            "requestUri": "http://localhost",
            "returnIdpCredential": True,
            "returnSecureToken": True,
        }
        resp_fb = requests.post(url_idp, params={"key": api_key}, json=payload_idp, timeout=10.0)
        data_fb = resp_fb.json() if resp_fb.content else {}
        if resp_fb.status_code != 200:
            return False, {}, _traduzir_erro_firebase(data_fb, "Falha ao autenticar conta Google no Firebase.")

        display_name = (data_fb.get("displayName") or data_fb.get("fullName") or "").strip()
        email = (data_fb.get("email") or "").strip()
        uid = (data_fb.get("localId") or "").strip()

        definir_sessao(
            id_token=data_fb.get("idToken", ""),
            refresh_token=data_fb.get("refreshToken", ""),
            uid=uid,
            email=email,
            nome=display_name,
            expires_in=int(data_fb.get("expiresIn", 3600)),
        )
        sessao = obter_sessao()
        sessao["display_name"] = display_name
        return True, sessao, ""
    except requests.RequestException as e:
        logger.error(f"Falha de rede no Firebase signInWithIdp: {e}")
        return False, {}, "Erro de conexão ao autenticar no Firebase."


def login_com_google(timeout_segundos: int = 120) -> Tuple[bool, Dict[str, Any], str]:
    """
    Executa o fluxo completo OAuth 2.0 Loopback com Google + Firebase signInWithIdp.
    Retorna (sucesso, dados_sessao, mensagem_erro).
    """
    api_key = get_api_key()
    if not api_key:
        return False, {}, "FIREBASE_WEB_API_KEY não configurada no config/.env."

    client_id, client_secret = get_google_oauth_config()
    if not client_id or not client_secret:
        return False, {}, "GOOGLE_CLIENT_ID ou GOOGLE_CLIENT_SECRET não configurados no config/.env."

    ok_cb, code, redirect_uri, err_cb = _aguardar_callback_oauth_google(
        client_id=client_id,
        timeout_segundos=timeout_segundos,
    )
    if not ok_cb:
        return False, {}, err_cb

    return autenticar_google_no_firebase(
        code=code,
        redirect_uri=redirect_uri,
        client_id=client_id,
        client_secret=client_secret,
        api_key=api_key,
    )
