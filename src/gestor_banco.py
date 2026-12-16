import logging
import random
import string
import time

from auth_manager import (
    cadastrar_email_senha,
    definir_sessao,
    enviar_recuperacao_senha,
    get_db_base_url,
    limpar_sessao,
    login_com_google,
    login_email_senha,
    obter_sessao,
    renovar_token,
    rtdb_request,
)
from world_manager import gerar_slug_mundo, criar_registro_mundo_dict

logger = logging.getLogger(__name__)

MAX_LOGS_ATIVIDADE = 30


def _normalizar_fila(raw_data):
    """Impede o Firebase de quebrar o Python com dicionários no lugar de arrays."""
    if isinstance(raw_data, dict):
        return [v for v in raw_data.values() if v is not None]
    elif isinstance(raw_data, list):
        return [x for x in raw_data if x is not None]
    return []


def _get_base_url(db_url=None):
    """Limpa a URL raiz para evitar formatação acidental do banco."""
    return get_db_base_url(db_url)


# ==========================================
# AUTENTICAÇÃO (FIREBASE AUTH REST API + PERFIL /usuarios/{uid})
# ==========================================
def cadastrar_usuario(db_url, email, senha, nome):
    """
    Cria conta no Firebase Auth (signUp) e salva perfil em /usuarios/{uid}
    contendo apenas nome, email e meus_servidores (NUNCA senha ou senha_hash).
    Retorna (sucesso, dados_ou_mensagem).
    """
    ok, sessao, err = cadastrar_email_senha(email, senha)
    if not ok:
        return False, err

    uid = sessao["uid"]
    email_norm = sessao.get("email") or email.strip()
    nome_limpo = nome.strip()
    dados_perfil = {
        "nome": nome_limpo,
        "email": email_norm,
        "meus_servidores": {},
    }

    try:
        req = rtdb_request("PUT", f"/usuarios/{uid}.json", db_url=db_url, json=dados_perfil, timeout=8.0)
        if req.status_code == 200:
            definir_sessao(
                id_token=sessao["id_token"],
                refresh_token=sessao["refresh_token"],
                uid=uid,
                email=email_norm,
                nome=nome_limpo,
            )
            return True, {
                "uid": uid,
                "email": email_norm,
                "nome": nome_limpo,
                "refresh_token": sessao["refresh_token"],
            }
        return False, f"Conta criada no Auth, mas erro ao salvar perfil no banco ({req.status_code})."
    except Exception as e:
        logger.error(f"Falha ao salvar perfil /usuarios/{uid}: {e}")
        return False, "Erro de conexão ao salvar o perfil."


def fazer_login(db_url, email, senha):
    """
    Autentica via Firebase Auth (signInWithPassword) e carrega /usuarios/{uid}.
    Retorna (sucesso, dados_sessao_ou_mensagem).
    """
    ok, sessao, err = login_email_senha(email, senha)
    if not ok:
        return False, err

    uid = sessao["uid"]
    email_norm = sessao.get("email") or email.strip()

    try:
        resp = rtdb_request("GET", f"/usuarios/{uid}.json", db_url=db_url, timeout=8.0)
        dados = resp.json() if resp.status_code == 200 else None

        if isinstance(dados, dict) and dados.get("nome"):
            nome = dados["nome"]
        else:
            # Conta existe no Firebase Auth mas ainda não tem perfil no RTDB -> cria perfil mínimo
            nome = email_norm.split("@")[0]
            rtdb_request(
                "PATCH",
                f"/usuarios/{uid}.json",
                db_url=db_url,
                json={"nome": nome, "email": email_norm},
                timeout=8.0,
            )

        definir_sessao(
            id_token=sessao["id_token"],
            refresh_token=sessao["refresh_token"],
            uid=uid,
            email=email_norm,
            nome=nome,
        )
        return True, {
            "uid": uid,
            "email": email_norm,
            "nome": nome,
            "refresh_token": sessao["refresh_token"],
        }
    except Exception as e:
        logger.error(f"Falha de rede ao carregar perfil /usuarios/{uid}: {e}")
        return False, "Erro de conexão ao carregar seu perfil."


def restaurar_sessao(db_url, refresh_token, email_fallback="", nome_fallback=""):
    """
    Restaura sessão persistida usando o refreshToken no Secure Token API
    e valida o perfil em /usuarios/{uid}.
    """
    ok, res = renovar_token(refresh_token)
    if not ok:
        limpar_sessao()
        return False, res

    sessao = obter_sessao()
    uid = sessao.get("uid")
    if not uid:
        limpar_sessao()
        return False, "Sessão inválida."

    try:
        resp = rtdb_request("GET", f"/usuarios/{uid}.json", db_url=db_url, timeout=8.0)
        dados = resp.json() if resp.status_code == 200 else {}
        if not isinstance(dados, dict):
            dados = {}
        nome = dados.get("nome") or nome_fallback or (email_fallback.split("@")[0] if email_fallback else "Jogador")
        email = dados.get("email") or email_fallback or sessao.get("email", "")

        definir_sessao(
            id_token=sessao["id_token"],
            refresh_token=sessao["refresh_token"],
            uid=uid,
            email=email,
            nome=nome,
        )
        return True, {
            "uid": uid,
            "email": email,
            "nome": nome,
            "refresh_token": sessao["refresh_token"],
        }
    except Exception as e:
        logger.error(f"Erro ao restaurar perfil do usuário {uid}: {e}")
        return False, "Erro de conexão ao restaurar sessão."


def recuperar_senha(email):
    """Wrapper para envio de e-mail de redefinição de senha via Firebase Auth."""
    return enviar_recuperacao_senha(email)


def fazer_login_google(db_url):
    """
    Realiza login/cadastro com Google (OAuth Loopback + Firebase signInWithIdp)
    e garante o perfil em /usuarios/{uid}:
    - Primeiro acesso (não existe no RTDB): cria {nome, email, meus_servidores: {}}.
    - Usuário existente: preserva nome e meus_servidores já salvos.
    """
    ok, sessao, err = login_com_google()
    if not ok:
        return False, err

    uid = sessao["uid"]
    email = (sessao.get("email") or "").strip()
    display_name = (sessao.get("display_name") or sessao.get("nome") or "").strip()
    nome_fallback = display_name or (email.split("@")[0] if "@" in email else "Jogador")

    try:
        resp = rtdb_request("GET", f"/usuarios/{uid}.json", db_url=db_url, timeout=8.0)
        dados_existentes = resp.json() if resp.status_code == 200 else None

        if isinstance(dados_existentes, dict):
            # Usuário já existe: preserva nome e meus_servidores
            nome_final = dados_existentes.get("nome") or nome_fallback
        else:
            # Primeiro acesso via Google: cria perfil completo no RTDB
            nome_final = nome_fallback
            perfil_novo = {
                "nome": nome_final,
                "email": email,
                "meus_servidores": {},
            }
            req_put = rtdb_request("PUT", f"/usuarios/{uid}.json", db_url=db_url, json=perfil_novo, timeout=8.0)
            if req_put.status_code != 200:
                return False, f"Autenticado no Google, mas falhou ao criar perfil ({req_put.status_code})."

        definir_sessao(
            id_token=sessao["id_token"],
            refresh_token=sessao["refresh_token"],
            uid=uid,
            email=email,
            nome=nome_final,
        )
        return True, {
            "uid": uid,
            "email": email,
            "nome": nome_final,
            "refresh_token": sessao["refresh_token"],
        }
    except Exception as e:
        logger.error(f"Erro ao sincronizar perfil Google /usuarios/{uid}: {e}")
        return False, "Erro de conexão ao carregar seu perfil."


# ==========================================
# FILA, CLUSTER E CHAVES DO SERVIDOR
# ==========================================
def alternar_fila(db_url, codigo_servidor, usuario, entrar=True):
    """Adiciona ou remove o usuário (nome de exibição) da fila de um servidor específico."""
    path_fila = f"/servidores/{codigo_servidor}/fila.json"
    try:
        resp = rtdb_request("GET", path_fila, db_url=db_url, timeout=5.0)
        fila = _normalizar_fila(resp.json())

        if entrar:
            if usuario not in fila:
                fila.append(usuario)
        else:
            if usuario in fila:
                fila.remove(usuario)

        rtdb_request("PUT", path_fila, db_url=db_url, json=fila, timeout=5.0)
        return True, fila
    except Exception as e:
        logger.error(f"Erro ao gerir fila: {e}")
        return False, []


def obter_dados_cluster(db_url, codigo_servidor):
    """Puxa o estado atual e a fila de um servidor específico."""
    path_cluster = f"/servidores/{codigo_servidor}/cluster.json"
    path_fila = f"/servidores/{codigo_servidor}/fila.json"
    try:
        resp_cluster = rtdb_request("GET", path_cluster, db_url=db_url, timeout=5.0)
        dados = resp_cluster.json() or {}
        if not isinstance(dados, dict):
            dados = {}

        resp_fila = rtdb_request("GET", path_fila, db_url=db_url, timeout=5.0)
        dados["fila"] = _normalizar_fila(resp_fila.json())
        return dados
    except Exception:
        return {}


def obter_chaves_servidor(db_url, codigo_servidor):
    """Baixa as chaves da API (Tailscale, DuckDNS, Rclone) exclusivas deste servidor."""
    try:
        resp = rtdb_request("GET", f"/servidores/{codigo_servidor}/chaves.json", db_url=db_url, timeout=5.0)
        chaves = resp.json() or {}
        return chaves if isinstance(chaves, dict) else {}
    except Exception as e:
        logger.error(f"Erro ao obter chaves do servidor: {e}")
        return {}


def gerar_codigo_convite(tamanho=6):
    """Gera um código alfanumérico aleatório de 6 dígitos."""
    caracteres = string.ascii_uppercase + string.digits
    return "".join(random.choice(caracteres) for _ in range(tamanho))


def criar_servidor(db_url, uid_dono, nome_servidor, ts_key, duck_domain, duck_token, rclone_token, versao_jogo, config_mundo=None):
    """Cria um novo servidor no banco com validação de conflitos, limite do DuckDNS e 1º mundo."""
    try:
        resp = rtdb_request("GET", "/servidores.json", db_url=db_url, timeout=5.0)
        todos_servidores = resp.json() or {}
        if not isinstance(todos_servidores, dict):
            todos_servidores = {}

        usos_do_duck_token = 0

        for cod, dados in todos_servidores.items():
            if not isinstance(dados, dict):
                continue
            chaves_existentes = dados.get("chaves", {}) or {}

            if duck_domain and chaves_existentes.get("duckdns_domain") == duck_domain:
                return False, "Este Domínio DuckDNS já está em uso por outro servidor!"

            if ts_key and chaves_existentes.get("tailscale_key") == ts_key:
                return False, "Esta Tailscale Key já está em uso. Crie uma nova para isolar a rede!"

            if duck_token and chaves_existentes.get("duckdns_token") == duck_token:
                usos_do_duck_token += 1

        if duck_token and usos_do_duck_token >= 5:
            return False, "Este Token do DuckDNS atingiu o limite máximo de 5 domínios (servidores)."

    except Exception as e:
        logger.error(f"Erro ao validar chaves exclusivas: {e}")
        return False, "Erro de rede ao validar as chaves de segurança."

    cfg_m = config_mundo if isinstance(config_mundo, dict) else {}
    nome_mundo = (cfg_m.get("nome") or "Temporada 1").strip() or "Temporada 1"
    id_mundo = gerar_slug_mundo(nome_mundo)
    registro_mundo = criar_registro_mundo_dict(
        nome=nome_mundo,
        seed=cfg_m.get("seed", ""),
        level_type=cfg_m.get("level_type", "default"),
        generate_structures=cfg_m.get("generate_structures", True),
        hardcore=cfg_m.get("hardcore", False),
        inicializado=False,
    )

    codigo = gerar_codigo_convite()
    dados_servidor = {
        "nome": nome_servidor,
        "versao": versao_jogo,
        "mundo_ativo": id_mundo,
        "mundos": {
            id_mundo: registro_mundo,
        },
        "chaves": {
            "tailscale_key": ts_key,
            "duckdns_domain": duck_domain,
            "duckdns_token": duck_token,
            "rclone_token": rclone_token,
        },
        "cluster": {
            "status": "OFFLINE",
            "host_ativo_ip": None,
            "timestamp_ultimo_save": 0,
        },
        "fila": [],
    }

    try:
        rtdb_request("PUT", f"/servidores/{codigo}.json", db_url=db_url, json=dados_servidor, timeout=5.0)
        rtdb_request("PATCH", f"/usuarios/{uid_dono}/meus_servidores.json", db_url=db_url, json={codigo: "admin"}, timeout=5.0)
        return True, codigo
    except Exception as e:
        logger.error(f"Erro ao criar servidor: {e}")
        return False, "Erro de rede ao criar o servidor."


def obter_servidores_do_usuario(db_url, uid_usuario):
    """Puxa a lista de todos os servidores aos quais o usuário (UID) tem acesso."""
    try:
        resp = rtdb_request("GET", f"/usuarios/{uid_usuario}/meus_servidores.json", db_url=db_url, timeout=5.0)
        meus_codigos = resp.json() or {}
        if not isinstance(meus_codigos, dict):
            return []

        lista_final = []
        for codigo, cargo in meus_codigos.items():
            resp_nome = rtdb_request("GET", f"/servidores/{codigo}/nome.json", db_url=db_url, timeout=5.0)
            nome = resp_nome.json() or "Servidor Desconhecido"

            resp_versao = rtdb_request("GET", f"/servidores/{codigo}/versao.json", db_url=db_url, timeout=5.0)
            versao = resp_versao.json() or "Vazio"

            lista_final.append({
                "codigo": codigo,
                "nome": nome,
                "cargo": cargo,
                "versao": versao,
            })

        return lista_final
    except Exception as e:
        logger.error(f"Erro ao buscar servidores: {e}")
        return []


def resgatar_convite(db_url, uid_usuario, codigo_convite):
    """Verifica se o código existe, se o usuário já não faz parte, e adiciona como membro."""
    codigo_convite = codigo_convite.upper().strip()
    try:
        resp = rtdb_request("GET", f"/servidores/{codigo_convite}/nome.json", db_url=db_url, timeout=5.0)
        nome_servidor = resp.json()

        if not nome_servidor:
            return False, "Código de convite inválido ou expirado."

        resp_perfil = rtdb_request("GET", f"/usuarios/{uid_usuario}/meus_servidores.json", db_url=db_url, timeout=5.0)
        meus_servidores_atuais = resp_perfil.json() or {}
        if not isinstance(meus_servidores_atuais, dict):
            meus_servidores_atuais = {}

        if codigo_convite in meus_servidores_atuais:
            return False, "Você já faz parte deste servidor!"

        rtdb_request(
            "PATCH",
            f"/usuarios/{uid_usuario}/meus_servidores.json",
            db_url=db_url,
            json={codigo_convite: "membro"},
            timeout=5.0,
        )
        return True, f"Entrou no servidor: {nome_servidor}!"
    except Exception as e:
        logger.error(f"Erro ao resgatar convite: {e}")
        return False, "Erro de rede ao validar o convite."


def deletar_servidor(db_url, codigo_servidor):
    """Deleta o servidor da nuvem e remove a referência de todos os usuários (Limpeza de Órfãos)."""
    try:
        rtdb_request("DELETE", f"/servidores/{codigo_servidor}.json", db_url=db_url, timeout=5.0)

        resp_users = rtdb_request("GET", "/usuarios.json", db_url=db_url, timeout=5.0)
        usuarios = resp_users.json() or {}
        if isinstance(usuarios, dict):
            for uid, dados in usuarios.items():
                if isinstance(dados, dict) and "meus_servidores" in dados and codigo_servidor in (dados["meus_servidores"] or {}):
                    rtdb_request("DELETE", f"/usuarios/{uid}/meus_servidores/{codigo_servidor}.json", db_url=db_url, timeout=5.0)

        return True, "Servidor deletado com sucesso."
    except Exception as e:
        logger.error(f"Erro ao deletar servidor: {e}")
        return False, "Erro de rede ao tentar deletar o servidor."


def sair_do_servidor(db_url, uid_usuario, codigo_servidor):
    """Remove o usuário (UID) do servidor."""
    try:
        rtdb_request("DELETE", f"/usuarios/{uid_usuario}/meus_servidores/{codigo_servidor}.json", db_url=db_url, timeout=5.0)
        return True, "Você saiu do servidor."
    except Exception as e:
        logger.error(f"Erro ao sair do servidor: {e}")
        return False, "Erro de rede ao tentar sair do servidor."


def obter_usuarios_servidor(db_url, codigo_servidor):
    """Retorna todos os usuários que fazem parte do servidor (identificados por UID)."""
    try:
        resp = rtdb_request("GET", "/usuarios.json", db_url=db_url, timeout=5.0)
        todos_usuarios = resp.json() or {}
        if not isinstance(todos_usuarios, dict):
            return True, []

        lista_usuarios = []
        for uid, dados in todos_usuarios.items():
            if not isinstance(dados, dict):
                continue
            meus = dados.get("meus_servidores") or {}
            if isinstance(meus, dict) and codigo_servidor in meus:
                cargo = meus[codigo_servidor]
                nome = dados.get("nome") or dados.get("email") or uid
                email = dados.get("email", "")
                lista_usuarios.append({"uid": uid, "nome": nome, "email": email, "cargo": cargo})

        ordem_cargo = {"admin": 0, "editor": 1, "membro": 2}
        lista_usuarios.sort(key=lambda x: (ordem_cargo.get(x["cargo"], 99), x["nome"].lower()))
        return True, lista_usuarios
    except Exception as e:
        logger.error(f"Erro ao buscar usuários do servidor: {e}")
        return False, "Erro ao buscar a lista de usuários."


def expulsar_membro(db_url, uid_alvo, codigo_servidor):
    """Remove um usuário (UID) do servidor pelo Admin."""
    try:
        rtdb_request("DELETE", f"/usuarios/{uid_alvo}/meus_servidores/{codigo_servidor}.json", db_url=db_url, timeout=5.0)
        return True, "Usuário expulso com sucesso."
    except Exception as e:
        logger.error(f"Erro ao expulsar membro: {e}")
        return False, "Erro de rede ao expulsar."


def definir_cargo_membro(db_url, uid_alvo, codigo_servidor, novo_cargo):
    """Define o cargo de um membro (UID) no servidor ('admin', 'editor' ou 'membro')."""
    if novo_cargo not in ("admin", "editor", "membro"):
        return False, "Cargo inválido."
    try:
        rtdb_request("PATCH", f"/usuarios/{uid_alvo}/meus_servidores.json", db_url=db_url, json={codigo_servidor: novo_cargo}, timeout=5.0)
        return True, f"Cargo atualizado para {novo_cargo.upper()}!"
    except Exception as e:
        logger.error(f"Erro ao atualizar cargo para {novo_cargo}: {e}")
        return False, "Erro de rede ao atualizar cargo."


def promover_admin(db_url, uid_alvo, codigo_servidor):
    """Promove um membro (UID) a administrador."""
    return definir_cargo_membro(db_url, uid_alvo, codigo_servidor, "admin")


def atualizar_tailscale_key(db_url, codigo_servidor, nova_key):
    """Atualiza a Tailscale Auth Key do servidor."""
    try:
        rtdb_request("PATCH", f"/servidores/{codigo_servidor}/chaves.json", db_url=db_url, json={"tailscale_key": nova_key}, timeout=5.0)
        return True, "Auth Key do Tailscale atualizada com sucesso!"
    except Exception as e:
        logger.error(f"Erro ao atualizar chave do tailscale: {e}")
        return False, "Erro de rede ao atualizar a chave."


def obter_duckdns_domain(db_url, codigo_servidor):
    """Lê apenas o domínio DuckDNS configurado para o servidor."""
    try:
        resp = rtdb_request("GET", f"/servidores/{codigo_servidor}/chaves/duckdns_domain.json", db_url=db_url, timeout=5.0)
        dominio = resp.json()
        return str(dominio).strip() if dominio else ""
    except Exception as e:
        logger.error(f"Erro ao obter duckdns_domain: {e}")
        return ""


def obter_versao_servidor(db_url, codigo_servidor):
    """Lê o identificador de motor/versão ({Motor}-{Versao}) configurado para o servidor."""
    try:
        resp = rtdb_request("GET", f"/servidores/{codigo_servidor}/versao.json", db_url=db_url, timeout=5.0)
        versao = resp.json()
        return str(versao).strip() if versao else ""
    except Exception as e:
        logger.error(f"Erro ao obter versao do servidor: {e}")
        return ""


def obter_manifesto_conteudo(db_url, codigo_servidor):
    """Retorna o manifesto JSON leve de mods/texturas do servidor no Firebase."""
    try:
        resp = rtdb_request("GET", f"/servidores/{codigo_servidor}/manifesto_conteudo.json", db_url=db_url, timeout=8.0)
        dados = resp.json()
        return dados if isinstance(dados, dict) else {}
    except Exception as e:
        logger.error(f"Erro ao obter manifesto de conteúdo: {e}")
        return {}


def salvar_itens_manifesto(db_url, codigo_servidor, itens):
    """Salva/mescla uma lista de itens no manifesto do servidor (PATCH no Firebase)."""
    if not itens:
        return True, "Nenhum item novo para salvar."

    payload = {}
    for item in itens:
        chave = str(item.get("project_id", "")).strip()
        if not chave:
            continue
        payload[chave] = {
            "project_id": chave,
            "nome": item.get("nome", chave),
            "tipo": item.get("tipo", "mod"),
            "filename": item.get("filename", ""),
            "download_url": item.get("download_url", ""),
            "sha1": item.get("sha1", ""),
            "sha512": item.get("sha512", ""),
            "client_side": item.get("client_side", "required"),
            "server_side": item.get("server_side", "required"),
        }
        if item.get("origem_modpack"):
            payload[chave]["origem_modpack"] = item["origem_modpack"]

    if not payload:
        return False, "Nenhum item válido para salvar no manifesto."

    try:
        resp = rtdb_request("PATCH", f"/servidores/{codigo_servidor}/manifesto_conteudo.json", db_url=db_url, json=payload, timeout=10.0)
        if resp.status_code == 200:
            return True, f"{len(payload)} item(ns) salvo(s) no manifesto."
        return False, f"Erro do Firebase ({resp.status_code}): {resp.text}"
    except Exception as e:
        logger.error(f"Erro ao salvar manifesto de conteúdo: {e}")
        return False, "Erro de rede ao salvar no manifesto."


def remover_item_manifesto(db_url, codigo_servidor, item_id):
    """Remove um item do manifesto de conteúdo do servidor no Firebase."""
    try:
        resp = rtdb_request("DELETE", f"/servidores/{codigo_servidor}/manifesto_conteudo/{item_id}.json", db_url=db_url, timeout=8.0)
        if resp.status_code == 200:
            return True, "Item removido do manifesto."
        return False, f"Erro do Firebase ({resp.status_code}): {resp.text}"
    except Exception as e:
        logger.error(f"Erro ao remover item do manifesto: {e}")
        return False, "Erro de rede ao remover item."


def registrar_log_atividade(db_url, codigo_servidor, usuario, acao, max_logs=MAX_LOGS_ATIVIDADE):
    """
    Registra um evento curto em /servidores/{codigo}/logs mantendo apenas
    os últimos 30 registros para não inflar o Firebase.
    """
    if not codigo_servidor or not acao:
        return False
    path_logs = f"/servidores/{codigo_servidor}/logs.json"
    try:
        resp = rtdb_request("GET", path_logs, db_url=db_url, timeout=5.0)
        logs = _normalizar_fila(resp.json())
        logs.append({
            "timestamp": int(time.time()),
            "usuario": str(usuario or "sistema"),
            "acao": str(acao).strip(),
        })
        if len(logs) > max_logs:
            logs = logs[-max_logs:]
        req = rtdb_request("PUT", path_logs, db_url=db_url, json=logs, timeout=5.0)
        return req.status_code == 200
    except Exception as e:
        logger.error(f"Erro ao registrar log de atividade: {e}")
        return False


def obter_logs_atividade(db_url, codigo_servidor):
    """Retorna os últimos logs de atividade do servidor (mais recentes primeiro)."""
    try:
        resp = rtdb_request("GET", f"/servidores/{codigo_servidor}/logs.json", db_url=db_url, timeout=5.0)
        logs = _normalizar_fila(resp.json())
        logs_validos = [l for l in logs if isinstance(l, dict)]
        logs_validos.sort(key=lambda x: x.get("timestamp", 0), reverse=True)
        return True, logs_validos
    except Exception as e:
        logger.error(f"Erro ao obter logs de atividade: {e}")
        return False, []


def atualizar_versao_servidor(db_url, codigo_servidor, nova_versao):
    """Atualiza o campo /servidores/{codigo}/versao (formato '{Motor}-{Versao}') no Firebase."""
    nova_versao = str(nova_versao or "").strip()
    if not codigo_servidor or not nova_versao:
        return False, "Código do servidor ou versão inválidos."
    try:
        resp = rtdb_request(
            "PUT",
            f"/servidores/{codigo_servidor}/versao.json",
            db_url=db_url,
            json=nova_versao,
            timeout=8.0,
        )
        if resp.status_code == 200:
            return True, f"Motor atualizado para {nova_versao}."
        return False, f"Erro do Firebase ({resp.status_code}): {resp.text}"
    except Exception as e:
        logger.error(f"Erro ao atualizar versão do servidor: {e}")
        return False, "Erro de rede ao atualizar o motor do servidor."


def substituir_manifesto_conteudo(db_url, codigo_servidor, manifesto):
    """Substitui integralmente /servidores/{codigo}/manifesto_conteudo (usado na restauração de backup)."""
    if not codigo_servidor:
        return False, "Código do servidor inválido."
    payload = manifesto if isinstance(manifesto, dict) else {}
    try:
        resp = rtdb_request(
            "PUT",
            f"/servidores/{codigo_servidor}/manifesto_conteudo.json",
            db_url=db_url,
            json=payload,
            timeout=10.0,
        )
        if resp.status_code == 200:
            return True, "Manifesto de conteúdo restaurado."
        return False, f"Erro do Firebase ({resp.status_code}): {resp.text}"
    except Exception as e:
        logger.error(f"Erro ao substituir manifesto de conteúdo: {e}")
        return False, "Erro de rede ao restaurar manifesto."


def _chave_firebase_backup(filename):
    return str(filename or "").replace(".", "_").replace("/", "_")


def salvar_meta_backup(db_url, codigo_servidor, mundo_id, filename, versao_motor="", motivo=""):
    """Salva metadados leves (motor e motivo) de um backup no Firebase para exibição na UI."""
    if not codigo_servidor or not filename:
        return False
    chave = _chave_firebase_backup(filename)
    mundo_key = mundo_id or "temporada_1"
    payload = {
        "filename": filename,
        "versao_motor": str(versao_motor or "").strip(),
        "motivo": str(motivo or "Backup manual").strip(),
        "timestamp": int(time.time()),
    }
    try:
        resp = rtdb_request(
            "PUT",
            f"/servidores/{codigo_servidor}/backups_meta/{mundo_key}/{chave}.json",
            db_url=db_url,
            json=payload,
            timeout=5.0,
        )
        return resp.status_code == 200
    except Exception as e:
        logger.warning(f"Falha ao salvar metadados do backup {filename}: {e}")
        return False


def obter_metas_backups(db_url, codigo_servidor, mundo_id):
    """Retorna dict {filename: {versao_motor, motivo, timestamp}} salvo no Firebase."""
    if not codigo_servidor:
        return {}
    mundo_key = mundo_id or "temporada_1"
    try:
        resp = rtdb_request(
            "GET",
            f"/servidores/{codigo_servidor}/backups_meta/{mundo_key}.json",
            db_url=db_url,
            timeout=5.0,
        )
        dados = resp.json()
        if not isinstance(dados, dict):
            return {}
        resultado = {}
        for _, item in dados.items():
            if isinstance(item, dict) and item.get("filename"):
                resultado[item["filename"]] = item
        return resultado
    except Exception as e:
        logger.warning(f"Falha ao ler metadados de backups: {e}")
        return {}
