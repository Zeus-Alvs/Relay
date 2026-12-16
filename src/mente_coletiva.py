import time
import logging
import requests
import shutil
import subprocess
import sys
import os
import threading
from dotenv import load_dotenv

# Atualiza o sys.path para achar os outros scripts em qualquer PC
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
    CURRENT_DIR = BASE_DIR
else:
    CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
    BASE_DIR = os.path.dirname(CURRENT_DIR)

sys.path.append(os.path.join(BASE_DIR, "ambiente_teste"))
sys.path.append(CURRENT_DIR)

DOTENV_PATH = os.path.join(BASE_DIR, "config", ".env")
try:
    load_dotenv(dotenv_path=DOTENV_PATH, encoding="utf-8-sig", override=True)
except Exception:
    pass

try:
    from auth_manager import rtdb_request, get_db_base_url
    from firebase_lock import get_cluster_state, acquire_lock
    from rclone_sync import rclone_pull, rclone_push, CREATE_NO_WINDOW
    from network_routing import tailscale_up, tailscale_down, get_tailscale_ip, update_duckdns
    from server_executor import run_minecraft_server, stop_minecraft_server
    from gestor_banco import (
        alternar_fila,
        obter_dados_cluster,
        obter_chaves_servidor,
        obter_manifesto_conteudo,
        obter_versao_servidor,
        registrar_log_atividade,
        atualizar_versao_servidor,
        substituir_manifesto_conteudo,
        salvar_meta_backup,
        obter_metas_backups,
    )
    from engine_manager import garantir_motor, garantir_eula
    from mod_manager import sincronizar_conteudo_paralelo, parse_motor_info
    from minecraft_sync import (
        obter_pastas_perfil,
        ativar_perfil_servidor,
        restaurar_perfil_original,
    )
    from backup_manager import (
        listar_backups,
        criar_backup_rotativo,
        restaurar_backup,
    )
    from world_manager import (
        PASTAS_MUNDO,
        obter_mundos_servidor,
        marcar_mundo_inicializado,
        limpar_pastas_mundo_local,
        obter_mundo_local_marcado,
        marcar_mundo_local,
        aplicar_config_geracao_properties,
        avaliar_risco_troca_motor,
        converter_dimensoes_paper_para_vanilla,
    )
except ImportError as e:
    print(f"Erro crítico de montagem (ImportError): {e}")
    sys.exit(1)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# --- Configurações / Variáveis de Ambiente ---
MY_ID_IP = "local-host-node"

# Filtro Triturador: Limpa qualquer lixo de URL
DB_URL_BASE = get_db_base_url()
DB_URL = f"{DB_URL_BASE}/.json" if DB_URL_BASE else ""

# Monta os caminhos dos executáveis e pastas dinamicamente
RCLONE_EXE = os.path.join(BASE_DIR, "dependencias", "rclone.exe")
LOCAL_DIR = os.path.join(BASE_DIR, "ambiente_teste", "world")
JAVA_EXE = os.path.join(BASE_DIR, "dependencias", "jre", "bin", "java.exe")
MOTORES_DIR = os.path.join(BASE_DIR, "dependencias", "motores")
SERVER_DIR = os.path.join(BASE_DIR, "ambiente_teste")
JAR_NAME = "server.jar"

GHOST_DOWNLOAD_INTERVAL = 10 * 60  # 10 minutos
_ghost_ativo = False

ARQUIVOS_GLOBAIS_SERVIDOR = (
    "server.properties",
    "whitelist.json",
    "ops.json",
    "banned-players.json",
    "banned-ips.json",
)


def _remote_server_root(codigo_servidor):
    return f"gdrive:Minecraft/Servidores/{codigo_servidor}"


def _remote_mundo_dir(codigo_servidor, mundo_id):
    return f"{_remote_server_root(codigo_servidor)}/mundos/{mundo_id}"


def _rclone_existe_remoto(rclone_conf_path, remote_path):
    cmd = [RCLONE_EXE, "lsf", remote_path, "--config", rclone_conf_path]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, **_rclone_subprocess_kwargs())
        return proc.returncode == 0 and bool((proc.stdout or "").strip())
    except Exception:
        return False


def _sincronizar_globais_pull(rclone_conf_path, codigo_servidor):
    """Puxa arquivos globais da raiz do servidor no Drive (server.properties, whitelist, ops, banned, config/)."""
    os.makedirs(SERVER_DIR, exist_ok=True)
    raiz_remota = _remote_server_root(codigo_servidor)
    for nome_arq in ARQUIVOS_GLOBAIS_SERVIDOR:
        cmd = [
            RCLONE_EXE, "copyto",
            f"{raiz_remota}/{nome_arq}",
            os.path.join(SERVER_DIR, nome_arq),
            "--config", rclone_conf_path,
        ]
        try:
            subprocess.run(cmd, capture_output=True, text=True, **_rclone_subprocess_kwargs())
        except Exception:
            pass

    if _rclone_existe_remoto(rclone_conf_path, f"{raiz_remota}/config"):
        rclone_pull(
            RCLONE_EXE,
            rclone_conf_path,
            f"{raiz_remota}/config",
            os.path.join(SERVER_DIR, "config"),
            blocking=True,
        )


def _sincronizar_globais_push(rclone_conf_path, codigo_servidor):
    """Envia arquivos globais da raiz do servidor para gdrive:Minecraft/Servidores/{codigo}/."""
    raiz_remota = _remote_server_root(codigo_servidor)
    for nome_arq in ARQUIVOS_GLOBAIS_SERVIDOR:
        caminho_local = os.path.join(SERVER_DIR, nome_arq)
        if os.path.isfile(caminho_local):
            cmd = [
                RCLONE_EXE, "copyto",
                caminho_local,
                f"{raiz_remota}/{nome_arq}",
                "--config", rclone_conf_path,
            ]
            try:
                subprocess.run(cmd, capture_output=True, text=True, **_rclone_subprocess_kwargs())
            except Exception as e:
                logger.warning(f"Falha ao enviar arquivo global {nome_arq}: {e}")

    pasta_cfg = os.path.join(SERVER_DIR, "config")
    if os.path.isdir(pasta_cfg):
        rclone_push(RCLONE_EXE, rclone_conf_path, pasta_cfg, f"{raiz_remota}/config")


def _baixar_mundo_ativo(rclone_conf_path, codigo_servidor, mundo_id):
    """
    Baixa world/, world_nether/ e world_the_end/ de mundos/{mundo_id}/ no Drive.
    Fallback automático para servidores antigos que ainda salvavam em /world na raiz.
    """
    marcador_atual = f"{codigo_servidor}:{mundo_id}"
    if obter_mundo_local_marcado(SERVER_DIR) != marcador_atual:
        limpar_pastas_mundo_local(SERVER_DIR)

    remote_mundo = _remote_mundo_dir(codigo_servidor, mundo_id)
    if _rclone_existe_remoto(rclone_conf_path, remote_mundo):
        for subpasta in PASTAS_MUNDO:
            remote_sub = f"{remote_mundo}/{subpasta}"
            if _rclone_existe_remoto(rclone_conf_path, remote_sub):
                rclone_pull(
                    RCLONE_EXE,
                    rclone_conf_path,
                    remote_sub,
                    os.path.join(SERVER_DIR, subpasta),
                    blocking=True,
                )
    else:
        # Compatibilidade com servidores legados que ainda tinham apenas /world na raiz
        legacy_world = f"{_remote_server_root(codigo_servidor)}/world"
        if _rclone_existe_remoto(rclone_conf_path, legacy_world):
            rclone_pull(RCLONE_EXE, rclone_conf_path, legacy_world, LOCAL_DIR, blocking=True)

    marcar_mundo_local(SERVER_DIR, codigo_servidor, mundo_id)


def _enviar_mundo_ativo(rclone_conf_path, codigo_servidor, mundo_id):
    """Envia world/, world_nether/ e world_the_end/ locais para mundos/{mundo_id}/ no Drive."""
    remote_mundo = _remote_mundo_dir(codigo_servidor, mundo_id)
    for subpasta in PASTAS_MUNDO:
        pasta_local = os.path.join(SERVER_DIR, subpasta)
        if os.path.isdir(pasta_local):
            rclone_push(RCLONE_EXE, rclone_conf_path, pasta_local, f"{remote_mundo}/{subpasta}")
    marcar_mundo_local(SERVER_DIR, codigo_servidor, mundo_id)

def preparar_rclone_conf(conteudo_token, codigo_servidor):
    """Gera um arquivo rclone.conf temporário e injeta o token do criador do servidor"""
    caminho_conf = os.path.join(BASE_DIR, "config", f"rclone_{codigo_servidor}.conf")
    
    with open(caminho_conf, "w", encoding="utf-8") as f:
        # Se colou só o JSON do token, monta a casca do Drive em volta
        if conteudo_token.strip().startswith("{"):
            f.write("[gdrive]\n")
            f.write("type = drive\n")
            f.write("scope = drive\n")
            f.write(f"token = {conteudo_token}\n")
        else:
            # Se colou o arquivo conf inteiro, salva direto
            f.write(conteudo_token)
            
    return caminho_conf

def _loop_ghost_download(callback_status, rclone_conf_path, codigo_servidor):
    """Thread que atualiza o mapa do mundo ativo silenciosamente a cada 10 minutos"""
    global _ghost_ativo
    
    while _ghost_ativo:
        time.sleep(GHOST_DOWNLOAD_INTERVAL)
        if _ghost_ativo:
            if callback_status: callback_status("Ghost Download: Sincronizando mapa em background...", "blue")
            try:
                mundo_ativo, mundos = obter_mundos_servidor(DB_URL, codigo_servidor)
                cfg = mundos.get(mundo_ativo, {})
                if cfg.get("inicializado", True):
                    _baixar_mundo_ativo(rclone_conf_path, codigo_servidor, mundo_ativo)
            except Exception as e:
                logger.error(f"Erro no Ghost Download: {e}")
            if _ghost_ativo and callback_status: 
                callback_status("Ghost Download concluído. Aguardando servidor...", "blue")

def release_firebase_lock(codigo_servidor):
    """Função atômica para devolver a liderança ao ecossistema."""
    path_cluster = f"/servidores/{codigo_servidor}/cluster.json"
    logger.info("Liberando o Lock no Firebase (Mudando status para OFFLINE)...")
    estado_livre = {
        "status": "OFFLINE",
        "host_ativo_ip": None,
        "timestamp_ultimo_save": int(time.time())
    }
    try:
        rtdb_request("PUT", path_cluster, db_url=DB_URL, json=estado_livre, timeout=5.0)
        logger.info("O nó declinou a liderança com sucesso.")
    except Exception as e:
        logger.error(f"Falha de rede ao tentar soltar o Mutex: {e}")

def sincronizar_mods_cliente_e_ativar(codigo_servidor, callback_status=None):
    """
    Baixa mods/texturas (client_side) para o perfil isolado do servidor e
    realiza o swap seguro na pasta .minecraft do jogador.
    """
    manifesto = obter_manifesto_conteudo(DB_URL, codigo_servidor)
    if not manifesto:
        return True

    pasta_mods, pasta_packs = obter_pastas_perfil(BASE_DIR, codigo_servidor)
    resumo = sincronizar_conteudo_paralelo(
        manifesto=manifesto,
        lado="client",
        pasta_mods=pasta_mods,
        pasta_resourcepacks=pasta_packs,
        callback_status=callback_status,
        max_workers=5,
    )
    if resumo["total"] > 0:
        ok_swap, msg_swap = ativar_perfil_servidor(BASE_DIR, codigo_servidor)
        if callback_status:
            callback_status(msg_swap, "blue" if ok_swap else "red")
        return ok_swap
    return True


def sincronizar_mods_servidor(codigo_servidor, callback_status=None):
    """
    Baixa apenas itens com server_side ('required' ou 'optional') diretamente
    para mods/ (Fabric) ou plugins/ (Paper) do servidor local antes de iniciar o Java.
    Servidores Vanilla não carregam mods/plugins no servidor.
    """
    versao_servidor = obter_versao_servidor(DB_URL, codigo_servidor)
    _, loader = parse_motor_info(versao_servidor)
    if loader == "vanilla":
        return True

    manifesto = obter_manifesto_conteudo(DB_URL, codigo_servidor)
    if not manifesto:
        return True

    subpasta = "plugins" if loader in ("paper", "spigot", "purpur", "bukkit", "folia") else "mods"
    pasta_destino_servidor = os.path.join(SERVER_DIR, subpasta)
    resumo = sincronizar_conteudo_paralelo(
        manifesto=manifesto,
        lado="server",
        pasta_mods=pasta_destino_servidor,
        pasta_resourcepacks=None,
        callback_status=callback_status,
        max_workers=5,
    )
    if resumo["erros"] > 0 and callback_status:
        callback_status(
            f"Aviso: {resumo['erros']} item(ns) do servidor falharam no download.", "orange"
        )
    return resumo["erros"] == 0


def sair_do_relay(nome_usuario, codigo_servidor):
    """Chamada quando o utilizador desiste da fila ou fecha o programa (Corta o sanguessuga)"""
    global _ghost_ativo
    _ghost_ativo = False
    logger.info("Saindo do Relay. Removendo da fila, restaurando .minecraft e cortando VPN...")
    alternar_fila(DB_URL, codigo_servidor, nome_usuario, entrar=False)
    restaurar_perfil_original(BASE_DIR)
    tailscale_down()

def _preparar_motor_e_eula(codigo_servidor, log_ui):
    """
    Garante que o server.jar do motor configurado no servidor exista localmente
    (baixando sob demanda caso ainda não esteja no PC), copia para SERVER_DIR
    e assegura eula=true em eula.txt.
    """
    versao_servidor = obter_versao_servidor(DB_URL, codigo_servidor)
    if versao_servidor and versao_servidor != "Vazio":
        ultimo_pct = {"val": -1}

        def _on_progresso(baixado, total):
            if total > 0:
                pct = int((baixado * 100) / total)
                if pct >= ultimo_pct["val"] + 10 or pct == 100:
                    ultimo_pct["val"] = pct
                    log_ui(f"Baixando motor {versao_servidor}... {pct}%", "orange")
            elif ultimo_pct["val"] == -1:
                ultimo_pct["val"] = 0
                log_ui(f"Baixando motor {versao_servidor}...", "orange")

        log_ui(f"Verificando motor {versao_servidor}...", "orange")
        caminho_jar = garantir_motor(
            versao_servidor,
            MOTORES_DIR,
            callback_progresso=_on_progresso,
        )
        pasta_motor = os.path.dirname(caminho_jar)
        os.makedirs(SERVER_DIR, exist_ok=True)
        shutil.copytree(pasta_motor, SERVER_DIR, dirs_exist_ok=True)

    garantir_eula(SERVER_DIR)


def executar_ciclo_host(nome_usuario, codigo_servidor, callback_status=None):
    def log_ui(mensagem, cor="gray"):
        logger.info(mensagem)
        if callback_status: callback_status(mensagem, cor)

    global _ghost_ativo
    lock_adquirido = False 
    url_cluster = f"{DB_URL_BASE}/servidores/{codigo_servidor}/cluster.json"
    # Caminho organizado por servidor
    remote_dir_dinamico = f"gdrive:Minecraft/Servidores/{codigo_servidor}/world"

    try:
        log_ui("Obtendo chaves de segurança do servidor...", "orange")
        chaves = obter_chaves_servidor(DB_URL, codigo_servidor)
        ts_key = chaves.get("tailscale_key")
        duck_domain = chaves.get("duckdns_domain")
        duck_token = chaves.get("duckdns_token")
        rclone_token = chaves.get("rclone_token")

        if not ts_key or not rclone_token:
            log_ui("Falha: Chaves essenciais (VPN/Drive) não encontradas.", "red")
            time.sleep(4)
            return

        rclone_conf_path = preparar_rclone_conf(rclone_token, codigo_servidor)

        # 1. O PEDÁGIO: Liga a VPN
        log_ui("Pagando pedágio: Conectando VPN (Tailscale)...", "orange")
        try:
            tailscale_up(ts_key)
        except ValueError as e:
            if str(e) == "ERRO_TS_EXPIRADA":
                log_ui("🛑 Tailscale Key Expirada ou Inválida! O Admin precisa atualizar.", "red")
                time.sleep(5)
                return
            else:
                raise e
        
        log_ui("Verificando cluster e Fila de Espera...", "orange")
        estado_cluster, etag = get_cluster_state(url_cluster)
        
        if estado_cluster is None:
            log_ui("Falha: Nó /cluster não encontrado ou erro de ETag.", "red")
            time.sleep(4)
            return

        # =========================================================
        # MODO CLIENTE (ENTRAR NA FILA E ACIONAR GHOST DOWNLOAD)
        # =========================================================
        if estado_cluster.get("status") == "ONLINE":
            log_ui("Servidor em uso! Sincronizando perfil de mods e entrando na fila...", "blue")
            sincronizar_mods_cliente_e_ativar(codigo_servidor, callback_status=callback_status)
            alternar_fila(DB_URL, codigo_servidor, nome_usuario, entrar=True)
            
            if not _ghost_ativo:
                _ghost_ativo = True
                threading.Thread(target=_loop_ghost_download, args=(callback_status, rclone_conf_path, codigo_servidor), daemon=True).start()
            
            time.sleep(3)
            return 

        # Verifica a Fila antes de assumir
        dados_completos = obter_dados_cluster(DB_URL, codigo_servidor)
        fila = dados_completos.get("fila", [])
        
        if fila and fila[0] != nome_usuario:
            log_ui(f"O próximo é {fila[0]}. Sincronizando perfil e entrando na fila...", "blue")
            sincronizar_mods_cliente_e_ativar(codigo_servidor, callback_status=callback_status)
            alternar_fila(DB_URL, codigo_servidor, nome_usuario, entrar=True)
            if not _ghost_ativo:
                _ghost_ativo = True
                threading.Thread(target=_loop_ghost_download, args=(callback_status, rclone_conf_path, codigo_servidor), daemon=True).start()
            time.sleep(3)
            return

        # =========================================================
        # MODO HOST (ASSUMIR O BASTÃO DO SERVIDOR)
        # =========================================================
        if not acquire_lock(url_cluster, None, nome_usuario, etag):
            log_ui("Falha: Outro jogador pegou a vaga no mesmo milissegundo.", "red")
            time.sleep(4)
            return

        lock_adquirido = True 
        _ghost_ativo = False 
        
        alternar_fila(DB_URL, codigo_servidor, nome_usuario, entrar=False)
        registrar_log_atividade(DB_URL, codigo_servidor, nome_usuario, "assumiu o Host")

        _preparar_motor_e_eula(codigo_servidor, log_ui)

        log_ui("Sincronizando mods do servidor e perfil do cliente...", "orange")
        sincronizar_mods_servidor(codigo_servidor, callback_status=callback_status)
        sincronizar_mods_cliente_e_ativar(codigo_servidor, callback_status=callback_status)

        mundo_ativo, mundos = obter_mundos_servidor(DB_URL, codigo_servidor)
        mundo_cfg = mundos.get(mundo_ativo, {})
        nome_mundo = mundo_cfg.get("nome", mundo_ativo)
        primeira_init = not bool(mundo_cfg.get("inicializado", True))

        log_ui("Sincronizando arquivos globais do servidor...", "orange")
        _sincronizar_globais_pull(rclone_conf_path, codigo_servidor)

        if primeira_init:
            log_ui(f"Gerando novo mundo '{nome_mundo}' pela primeira vez...", "orange")
            limpar_pastas_mundo_local(SERVER_DIR)
            aplicar_config_geracao_properties(SERVER_DIR, mundo_cfg)
            marcar_mundo_local(SERVER_DIR, codigo_servidor, mundo_ativo)
        else:
            log_ui(f"Transferindo mapa do mundo '{nome_mundo}' (Rclone)...", "orange")
            _baixar_mundo_ativo(rclone_conf_path, codigo_servidor, mundo_ativo)

        ip_virtual = get_tailscale_ip()
        if ip_virtual and duck_domain and duck_token:
            log_ui(f"Roteando DNS para {ip_virtual}...", "orange")
            update_duckdns(duck_domain, duck_token, ip_virtual)

        if primeira_init:
            marcar_mundo_inicializado(DB_URL, codigo_servidor, mundo_ativo)

        log_ui(f"ONLINE ({nome_mundo})! Feche a janela do jogo para passar o bastão.", "green")
        run_minecraft_server(JAVA_EXE, SERVER_DIR, JAR_NAME)

        log_ui(f"Server fechado. Salvando '{nome_mundo}' e configs na nuvem...", "orange")
        time.sleep(5)
        _enviar_mundo_ativo(rclone_conf_path, codigo_servidor, mundo_ativo)
        _sincronizar_globais_push(rclone_conf_path, codigo_servidor)

    except Exception as e:
        logger.error(f"Erro Crítico no ciclo: {e}")
        log_ui(f"Erro Interno: {e}", "red")
        time.sleep(5)
        
    finally:
        if lock_adquirido:
            log_ui("Desmontando VPN, restaurando .minecraft e liberando bastão...", "orange")
            restaurar_perfil_original(BASE_DIR)
            tailscale_down()
            release_firebase_lock(codigo_servidor)
            log_ui("Standby", "gray")

def encerrar_host_local():
    """Função exportada para o Launcher acionar o Teardown de forma segura."""
    logger.info("Recebido sinal da Interface para encerrar o servidor.")
    stop_minecraft_server()

def deletar_mundo_local():
    """Apaga as pastas world/world_nether/world_the_end locais para forçar um download limpo."""
    removidas = limpar_pastas_mundo_local(SERVER_DIR)
    return removidas > 0

def sincronizacao_manual(codigo_servidor, modo="pull_world", callback_status=None):
    """Permite ao Launcher forçar downloads ou uploads manuais sem iniciar o Minecraft"""
    def log_ui(msg, cor="gray"):
        logger.info(msg)
        if callback_status: callback_status(msg, cor)

    try:
        log_ui("Autenticando na nuvem...", "orange")
        chaves = obter_chaves_servidor(DB_URL, codigo_servidor)
        rclone_token = chaves.get("rclone_token")

        if not rclone_token:
            log_ui("Falha: Token do Drive não encontrado.", "red")
            return

        rclone_conf_path = preparar_rclone_conf(rclone_token, codigo_servidor)
        mundo_ativo, _ = obter_mundos_servidor(DB_URL, codigo_servidor)
        
        if modo == "pull_world":
            log_ui(f"Baixando mapa do mundo ativo ({mundo_ativo})...", "blue")
            _sincronizar_globais_pull(rclone_conf_path, codigo_servidor)
            _baixar_mundo_ativo(rclone_conf_path, codigo_servidor, mundo_ativo)
            log_ui("Download concluído com sucesso!", "green")
            
        elif modo == "push_admin":
            log_ui(f"[ADMIN] Enviando configs globais e mundo '{mundo_ativo}' para a nuvem...", "blue")
            time.sleep(2)
            _enviar_mundo_ativo(rclone_conf_path, codigo_servidor, mundo_ativo)
            _sincronizar_globais_push(rclone_conf_path, codigo_servidor)
            log_ui("Upload Master concluído! Todos os membros receberão as alterações.", "green")

    except Exception as e:
        log_ui(f"Erro na sincronização: {e}", "red")


def _rclone_subprocess_kwargs():
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    return kwargs


def _baixar_server_properties_se_existir(rclone_conf_path, codigo_servidor):
    """Puxa server.properties do Drive se existir, garantindo que o próximo Host receba alterações."""
    remote_props = f"gdrive:Minecraft/Servidores/{codigo_servidor}/server.properties"
    local_props = os.path.join(SERVER_DIR, "server.properties")
    os.makedirs(SERVER_DIR, exist_ok=True)
    cmd = [RCLONE_EXE, "copyto", remote_props, local_props, "--config", rclone_conf_path]
    try:
        subprocess.run(cmd, capture_output=True, text=True, **_rclone_subprocess_kwargs())
    except Exception as e:
        logger.warning(f"Não foi possível baixar server.properties remoto: {e}")


def sincronizar_server_properties_push(codigo_servidor, callback_status=None):
    """Envia apenas o server.properties local para a pasta do servidor no Google Drive."""
    def log_ui(msg, cor="gray"):
        logger.info(msg)
        if callback_status:
            callback_status(msg, cor)

    local_props = os.path.join(SERVER_DIR, "server.properties")
    if not os.path.isfile(local_props):
        return False, "Arquivo server.properties não encontrado localmente."

    chaves = obter_chaves_servidor(DB_URL, codigo_servidor)
    rclone_token = chaves.get("rclone_token")
    if not rclone_token:
        return False, "Token do Google Drive não encontrado."

    rclone_conf_path = preparar_rclone_conf(rclone_token, codigo_servidor)
    remote_props = f"gdrive:Minecraft/Servidores/{codigo_servidor}/server.properties"
    cmd = [RCLONE_EXE, "copyto", local_props, remote_props, "--config", rclone_conf_path]
    try:
        log_ui("Sincronizando server.properties com o Google Drive...", "orange")
        proc = subprocess.run(cmd, capture_output=True, text=True, **_rclone_subprocess_kwargs())
        if proc.returncode == 0:
            log_ui("server.properties salvo e sincronizado na nuvem!", "green")
            return True, "server.properties sincronizado com sucesso."
        err = (proc.stderr or "").strip()
        log_ui(f"Erro ao sincronizar server.properties: {err}", "red")
        return False, f"Falha no Rclone: {err}"
    except Exception as e:
        log_ui(f"Erro ao enviar server.properties: {e}", "red")
        return False, str(e)


def _obter_rclone_conf_servidor(codigo_servidor):
    chaves = obter_chaves_servidor(DB_URL, codigo_servidor)
    rclone_token = chaves.get("rclone_token")
    if not rclone_token:
        return None, "Token do Google Drive não encontrado para este servidor."
    return preparar_rclone_conf(rclone_token, codigo_servidor), ""


def _limpar_jar_local_servidor():
    """Remove server.jar antigo da pasta de execução para forçar uso do novo motor no próximo boot."""
    jar_path = os.path.join(SERVER_DIR, "server.jar")
    if os.path.isfile(jar_path):
        try:
            os.remove(jar_path)
            logger.info(f"server.jar antigo removido: {jar_path}")
        except OSError as e:
            logger.warning(f"Não foi possível remover server.jar antigo: {e}")


def listar_backups_servidor(codigo_servidor):
    conf_path, err = _obter_rclone_conf_servidor(codigo_servidor)
    if not conf_path:
        return False, [], err
    mundo_ativo, _ = obter_mundos_servidor(DB_URL, codigo_servidor)
    ok, lista, err_list = listar_backups(RCLONE_EXE, conf_path, codigo_servidor, mundo_id=mundo_ativo)
    if not ok:
        return False, [], err_list

    metas = obter_metas_backups(DB_URL, codigo_servidor, mundo_ativo)
    for item in lista:
        m = metas.get(item["filename"], {})
        item["versao_motor"] = m.get("versao_motor", "")
        item["motivo"] = m.get("motivo", "")
    return True, lista, ""


def criar_backup_servidor(codigo_servidor, callback_status=None, motivo="Backup manual"):
    conf_path, err = _obter_rclone_conf_servidor(codigo_servidor)
    if not conf_path:
        return False, err
    mundo_ativo, _ = obter_mundos_servidor(DB_URL, codigo_servidor)
    versao_atual = obter_versao_servidor(DB_URL, codigo_servidor)
    manifesto_atual = obter_manifesto_conteudo(DB_URL, codigo_servidor)
    meta_out = {}

    ok, msg = criar_backup_rotativo(
        RCLONE_EXE,
        conf_path,
        codigo_servidor,
        LOCAL_DIR,
        callback_status=callback_status,
        mundo_id=mundo_ativo,
        versao_motor=versao_atual,
        manifesto_conteudo=manifesto_atual,
        motivo=motivo,
        meta_out=meta_out,
    )
    if ok and meta_out.get("filename"):
        salvar_meta_backup(
            DB_URL,
            codigo_servidor,
            mundo_ativo,
            meta_out["filename"],
            versao_motor=versao_atual,
            motivo=motivo,
        )
    return ok, msg


def restaurar_backup_servidor(codigo_servidor, nome_arquivo, callback_status=None):
    """
    Restaura o mapa do backup e, se o backup for v2 (com _relay_backup_meta.json),
    também restaura automaticamente o motor/versão e o manifesto de mods/plugins no Firebase.
    Retorna (ok, mensagem, meta_dict).
    """
    conf_path, err = _obter_rclone_conf_servidor(codigo_servidor)
    if not conf_path:
        return False, err, {}
    mundo_ativo, _ = obter_mundos_servidor(DB_URL, codigo_servidor)
    ok, msg, meta = restaurar_backup(
        RCLONE_EXE,
        conf_path,
        codigo_servidor,
        nome_arquivo,
        LOCAL_DIR,
        callback_status=callback_status,
        mundo_id=mundo_ativo,
        retornar_meta=True,
    )
    if not ok:
        return False, msg, meta

    detalhes = []
    versao_salva = (meta.get("versao_motor") or "").strip()
    if versao_salva:
        if callback_status:
            callback_status(f"Restaurando motor {versao_salva} no servidor...", "orange")
        ok_v, msg_v = atualizar_versao_servidor(DB_URL, codigo_servidor, versao_salva)
        if ok_v:
            _limpar_jar_local_servidor()
            detalhes.append(f"motor {versao_salva}")
        else:
            logger.warning(f"Mapa restaurado, mas falhou ao restaurar motor '{versao_salva}': {msg_v}")

    if meta.get("schema") == 2 and "manifesto_conteudo" in meta:
        if callback_status:
            callback_status("Restaurando lista de mods/plugins do backup...", "orange")
        ok_m, _ = substituir_manifesto_conteudo(
            DB_URL, codigo_servidor, meta.get("manifesto_conteudo") or {}
        )
        if ok_m:
            qtd = len(meta.get("manifesto_conteudo") or {})
            detalhes.append(f"{qtd} item(ns) no manifesto")

    if detalhes:
        msg = f"{msg} Restaurado também: {', '.join(detalhes)}."
    return True, msg, meta


def trocar_motor_servidor(codigo_servidor, nova_versao, callback_status=None):
    """
    Troca o motor/versão de um servidor já existente com preservação máxima:
    1. Exige servidor OFFLINE.
    2. Baixa o estado mais recente do mundo ativo da nuvem.
    3. Cria backup completo automático (mundo + motor atual + manifesto); aborta se falhar.
    4. Se estiver saindo de Paper -> Vanilla/Fabric, converte DIM-1 e DIM1 para world/ e envia ao Drive.
    5. Limpa server.jar antigo local e atualiza /servidores/{codigo}/versao no Firebase.
    """
    def log_ui(msg, cor="orange"):
        logger.info(msg)
        if callback_status:
            callback_status(msg, cor)

    nova_versao = str(nova_versao or "").strip()
    if not codigo_servidor or not nova_versao or "-" not in nova_versao:
        return False, "Informe um motor e versão válidos (ex: Fabric-1.21.4)."

    dados_cluster = obter_dados_cluster(DB_URL, codigo_servidor)
    status_atual = str((dados_cluster or {}).get("status", "OFFLINE")).upper()
    if status_atual in ("ONLINE", "INICIANDO"):
        return False, f"O servidor precisa estar OFFLINE para trocar o motor (estado atual: {status_atual})."

    versao_atual = obter_versao_servidor(DB_URL, codigo_servidor) or "Desconhecido"
    if versao_atual.strip().lower() == nova_versao.lower():
        return False, f"O servidor já está configurado com {nova_versao}."

    conf_path, err = _obter_rclone_conf_servidor(codigo_servidor)
    if not conf_path:
        return False, err

    mundo_ativo, _ = obter_mundos_servidor(DB_URL, codigo_servidor)
    manifesto_atual = obter_manifesto_conteudo(DB_URL, codigo_servidor)

    # 1. Puxa a cópia mais recente do mundo ativo do Drive antes do backup e conversão
    log_ui(f"Sincronizando mundo ativo '{mundo_ativo}' do Google Drive...", "orange")
    os.makedirs(SERVER_DIR, exist_ok=True)
    limpar_pastas_mundo_local(SERVER_DIR)
    _baixar_mundo_ativo(conf_path, codigo_servidor, mundo_ativo)
    marcar_mundo_local(SERVER_DIR, codigo_servidor, mundo_ativo)

    # 2. Backup automático completo obrigatório (quando o mundo já existe)
    backup_criado = False
    if os.path.isdir(LOCAL_DIR):
        log_ui(f"Criando backup automático de segurança ({versao_atual})...", "orange")
        motivo_bkp = f"Pré-troca ({versao_atual} → {nova_versao})"
        meta_out = {}
        ok_bkp, msg_bkp = criar_backup_rotativo(
            RCLONE_EXE,
            conf_path,
            codigo_servidor,
            LOCAL_DIR,
            callback_status=callback_status,
            mundo_id=mundo_ativo,
            versao_motor=versao_atual,
            manifesto_conteudo=manifesto_atual,
            motivo=motivo_bkp,
            meta_out=meta_out,
        )
        if not ok_bkp:
            return False, f"Troca cancelada por segurança — falha no backup automático: {msg_bkp}"
        backup_criado = True
        if meta_out.get("filename"):
            salvar_meta_backup(
                DB_URL,
                codigo_servidor,
                mundo_ativo,
                meta_out["filename"],
                versao_motor=versao_atual,
                motivo=motivo_bkp,
            )

    # 3. Conversão automática Paper -> Vanilla/Fabric (DIM-1 e DIM1 de volta para world/)
    analise = avaliar_risco_troca_motor(versao_atual, nova_versao, len(manifesto_atual))
    if analise.get("precisa_converter_paper") and os.path.isdir(LOCAL_DIR):
        log_ui("Convertendo dimensões do Paper (Nether/End) para Vanilla/Fabric...", "orange")
        ok_conv, msg_conv = converter_dimensoes_paper_para_vanilla(SERVER_DIR)
        if not ok_conv:
            return False, f"Falha na conversão de dimensões (backup salvo com segurança): {msg_conv}"

        log_ui("Enviando mundo convertido para o Google Drive...", "orange")
        remote_world_base = f"gdrive:Minecraft/Servidores/{codigo_servidor}/mundos/{mundo_ativo}"
        ok_push = rclone_push(RCLONE_EXE, conf_path, LOCAL_DIR, f"{remote_world_base}/world")
        if not ok_push:
            return False, "Dimensões convertidas localmente, mas falhou ao enviar para o Drive (backup salvo)."
        for pasta_extra in ("world_nether", "world_the_end"):
            try:
                subprocess.run(
                    [RCLONE_EXE, "purge", f"{remote_world_base}/{pasta_extra}", "--config", conf_path],
                    capture_output=True,
                    text=True,
                    **_rclone_subprocess_kwargs(),
                )
            except Exception:
                pass

    # 4. Limpa server.jar antigo e grava a nova versão no Firebase
    _limpar_jar_local_servidor()
    log_ui(f"Atualizando motor para {nova_versao} no Firebase...", "orange")
    ok_upd, msg_upd = atualizar_versao_servidor(DB_URL, codigo_servidor, nova_versao)
    if not ok_upd:
        return False, msg_upd

    extra = " Backup completo salvo com o motor anterior." if backup_criado else ""
    return True, f"Motor alterado de {versao_atual} para {nova_versao} com sucesso!{extra}"