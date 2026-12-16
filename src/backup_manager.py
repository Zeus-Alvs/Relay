import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from rclone_sync import CREATE_NO_WINDOW, rclone_push

logger = logging.getLogger(__name__)

MAX_BACKUPS = 5
BACKUP_META_FILENAME = "_relay_backup_meta.json"
WORLD_FOLDERS = ("world", "world_nether", "world_the_end")
BACKUP_FILENAME_RE = re.compile(
    r"^world_(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})(?:-(\d{2}))?\.zip$"
)


def _subprocess_kwargs() -> dict:
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    return kwargs


def formatar_nome_backup(nome_arquivo: str) -> str:
    """Converte 'world_2026-12-03_14-30.zip' em '03/12/2026 às 14:30'."""
    match = BACKUP_FILENAME_RE.match(os.path.basename(nome_arquivo))
    if not match:
        return nome_arquivo
    ano, mes, dia, hora, minuto, seg = match.groups()
    if seg:
        return f"{dia}/{mes}/{ano} às {hora}:{minuto}:{seg}"
    return f"{dia}/{mes}/{ano} às {hora}:{minuto}"


def gerar_nome_backup(agora: Optional[datetime] = None) -> str:
    """Gera nome padrão de backup do mundo com data e hora."""
    dt = agora or datetime.now()
    return dt.strftime("world_%Y-%m-%d_%H-%M.zip")


def ler_meta_backup_zip(origem_zip: str) -> Dict[str, Any]:
    """Lê _relay_backup_meta.json de um backup v2, ou retorna {} para backups v1 legados."""
    if not os.path.isfile(origem_zip):
        return {}
    try:
        with zipfile.ZipFile(origem_zip, "r") as zf:
            if BACKUP_META_FILENAME not in zf.namelist():
                return {}
            raw = zf.read(BACKUP_META_FILENAME).decode("utf-8", errors="replace")
            dados = json.loads(raw)
            return dados if isinstance(dados, dict) else {}
    except Exception as e:
        logger.warning(f"Não foi possível ler metadados do backup '{origem_zip}': {e}")
        return {}


def criar_zip_mundo(
    world_dir: str,
    destino_zip: str,
    versao_motor: str = "",
    mundo_id: str = "",
    manifesto_conteudo: Optional[Dict[str, Any]] = None,
    motivo: str = "",
    incluir_dimensoes_paper: bool = True,
) -> Tuple[bool, str]:
    """
    Compacta a pasta world/ (e world_nether/ / world_the_end/ quando presentes) em um .zip v2
    com _relay_backup_meta.json preservando motor e manifesto de mods/plugins.
    """
    if not os.path.isdir(world_dir):
        return False, "Pasta 'world' não encontrada localmente."

    server_dir = os.path.dirname(os.path.abspath(world_dir))
    pastas_para_zipar: List[Tuple[str, str]] = [("world", os.path.abspath(world_dir))]

    if incluir_dimensoes_paper:
        for extra in ("world_nether", "world_the_end"):
            caminho_extra = os.path.join(server_dir, extra)
            if os.path.isdir(caminho_extra):
                pastas_para_zipar.append((extra, caminho_extra))

    meta = {
        "schema": 2,
        "versao_motor": (versao_motor or "").strip(),
        "mundo_id": (mundo_id or "").strip(),
        "criado_em": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "motivo": (motivo or "Backup manual").strip(),
        "pastas_incluidas": [nome for nome, _ in pastas_para_zipar],
        "manifesto_conteudo": manifesto_conteudo if isinstance(manifesto_conteudo, dict) else {},
    }

    try:
        os.makedirs(os.path.dirname(os.path.abspath(destino_zip)), exist_ok=True)
        with zipfile.ZipFile(destino_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(BACKUP_META_FILENAME, json.dumps(meta, ensure_ascii=False, indent=2))
            for nome_pasta, caminho_pasta in pastas_para_zipar:
                for raiz, _, arquivos in os.walk(caminho_pasta):
                    for arq in arquivos:
                        caminho_completo = os.path.join(raiz, arq)
                        caminho_rel = os.path.relpath(caminho_completo, caminho_pasta)
                        arcname = os.path.join(nome_pasta, caminho_rel).replace("\\", "/")
                        zf.write(caminho_completo, arcname=arcname)
        return True, destino_zip
    except Exception as e:
        logger.error(f"Erro ao compactar pasta world: {e}")
        return False, f"Erro ao compactar o mundo: {e}"


def extrair_backup_completo(origem_zip: str, world_dir: str) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Extrai um backup .zip (schema v2 com world*/ + metadados, ou v1 legado contendo apenas
    o conteúdo de world/) de forma segura e atômica, limpando restos de dimensões antigas.
    Retorna (ok, mensagem, metadados).
    """
    if not os.path.isfile(origem_zip):
        return False, "Arquivo de backup não encontrado.", {}

    server_dir = os.path.dirname(os.path.abspath(world_dir))
    os.makedirs(server_dir, exist_ok=True)
    pasta_temp = os.path.join(server_dir, "_world_restore_tmp")

    try:
        if os.path.exists(pasta_temp):
            shutil.rmtree(pasta_temp, ignore_errors=True)
        os.makedirs(pasta_temp, exist_ok=True)

        meta: Dict[str, Any] = {}
        with zipfile.ZipFile(origem_zip, "r") as zf:
            # Proteção contra Zip Slip
            abs_temp = os.path.abspath(pasta_temp)
            for member in zf.infolist():
                target = os.path.abspath(os.path.join(pasta_temp, member.filename))
                if not target.startswith(abs_temp + os.sep) and target != abs_temp:
                    raise ValueError(f"Entrada inválida no zip: {member.filename}")
            zf.extractall(pasta_temp)

            meta_path = os.path.join(pasta_temp, BACKUP_META_FILENAME)
            if os.path.isfile(meta_path):
                try:
                    with open(meta_path, "r", encoding="utf-8", errors="replace") as mf:
                        lido = json.load(mf)
                        if isinstance(lido, dict):
                            meta = lido
                except Exception:
                    meta = {}

        eh_v2 = (
            meta.get("schema") == 2
            or os.path.isdir(os.path.join(pasta_temp, "world"))
        )

        pastas_restauradas: List[str] = []
        if eh_v2:
            # Limpa world/, world_nether/, world_the_end/ antigos para evitar mistura de dimensões
            for pasta_w in WORLD_FOLDERS:
                alvo = os.path.join(server_dir, pasta_w)
                if os.path.exists(alvo):
                    shutil.rmtree(alvo)
                origem_w = os.path.join(pasta_temp, pasta_w)
                if os.path.isdir(origem_w):
                    shutil.move(origem_w, alvo)
                    pastas_restauradas.append(pasta_w)
            shutil.rmtree(pasta_temp, ignore_errors=True)
        else:
            # Retrocompatibilidade com backups v1 (arquivos de world/ na raiz do zip)
            if os.path.exists(world_dir):
                shutil.rmtree(world_dir)
            os.rename(pasta_temp, world_dir)
            pastas_restauradas.append("world")

        meta["pastas_restauradas"] = pastas_restauradas
        return True, "Mundo restaurado localmente.", meta
    except Exception as e:
        logger.error(f"Erro ao extrair backup do mundo: {e}")
        if os.path.exists(pasta_temp):
            shutil.rmtree(pasta_temp, ignore_errors=True)
        return False, f"Erro ao extrair backup: {e}", {}


def extrair_zip_mundo(origem_zip: str, world_dir: str) -> Tuple[bool, str]:
    """Substitui a pasta world/ (e dimensões Paper, se houver) pelo conteúdo do backup .zip."""
    ok, msg, _ = extrair_backup_completo(origem_zip, world_dir)
    return ok, msg


def _remote_backups_dir(codigo_servidor: str, mundo_id: Optional[str] = None) -> str:
    base = f"gdrive:Minecraft/Servidores/{codigo_servidor}/backups"
    if mundo_id:
        return f"{base}/{mundo_id}"
    return base


def _remote_world_base_dir(codigo_servidor: str, mundo_id: Optional[str] = None) -> str:
    if mundo_id:
        return f"gdrive:Minecraft/Servidores/{codigo_servidor}/mundos/{mundo_id}"
    return f"gdrive:Minecraft/Servidores/{codigo_servidor}"


def _remote_world_dir(codigo_servidor: str, mundo_id: Optional[str] = None) -> str:
    return f"{_remote_world_base_dir(codigo_servidor, mundo_id)}/world"


def listar_backups(
    rclone_exe: str,
    rclone_conf_path: str,
    codigo_servidor: str,
    mundo_id: Optional[str] = None,
) -> Tuple[bool, List[Dict[str, str]], str]:
    """
    Lista os backups .zip na subpasta backups/{mundo_id}/ do servidor no Google Drive,
    ordenados do mais recente para o mais antigo.
    """
    remote_dir = _remote_backups_dir(codigo_servidor, mundo_id)
    cmd = [
        rclone_exe,
        "lsf",
        remote_dir,
        "--config", rclone_conf_path,
        "--files-only",
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, **_subprocess_kwargs()
        )
        if proc.returncode != 0:
            stderr_l = (proc.stderr or "").lower()
            # Diretório backups/ ainda não existe no Drive -> lista vazia sem erro
            if "directory not found" in stderr_l or "not found" in stderr_l:
                return True, [], ""
            return False, [], f"Falha ao listar backups: {(proc.stderr or '').strip()}"

        arquivos = [
            linha.strip()
            for linha in (proc.stdout or "").splitlines()
            if linha.strip().endswith(".zip")
        ]
        # Ordenação lexicográfica decrescente (YYYY-MM-DD_HH-MM garante mais recente primeiro)
        arquivos.sort(reverse=True)
        resultado = [
            {
                "filename": nome,
                "label": formatar_nome_backup(nome),
            }
            for nome in arquivos
        ]
        return True, resultado, ""
    except FileNotFoundError:
        return False, [], f"rclone.exe não encontrado em '{rclone_exe}'."
    except Exception as e:
        logger.error(f"Erro ao listar backups: {e}")
        return False, [], f"Erro ao listar backups: {e}"


def aplicar_rotacao_fifo(
    rclone_exe: str,
    rclone_conf_path: str,
    codigo_servidor: str,
    max_backups: int = MAX_BACKUPS,
    mundo_id: Optional[str] = None,
) -> int:
    """
    Mantém no máximo `max_backups` arquivos mais recentes na pasta backups/{mundo_id}/,
    removendo os mais antigos via `rclone deletefile`. Retorna quantidade removida.
    """
    ok, backups, _ = listar_backups(rclone_exe, rclone_conf_path, codigo_servidor, mundo_id=mundo_id)
    if not ok or len(backups) <= max_backups:
        return 0

    excedentes = backups[max_backups:]
    removidos = 0
    remote_base = _remote_backups_dir(codigo_servidor, mundo_id)
    for item in excedentes:
        remote_file = f"{remote_base}/{item['filename']}"
        cmd = [
            rclone_exe,
            "deletefile",
            remote_file,
            "--config", rclone_conf_path,
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, **_subprocess_kwargs())
            if proc.returncode == 0:
                removidos += 1
                logger.info(f"Backup antigo removido (FIFO): {item['filename']}")
        except Exception as e:
            logger.warning(f"Falha ao remover backup antigo {item['filename']}: {e}")
    return removidos


def criar_backup_rotativo(
    rclone_exe: str,
    rclone_conf_path: str,
    codigo_servidor: str,
    world_dir: str,
    callback_status: Optional[Callable[[str, str], None]] = None,
    max_backups: int = MAX_BACKUPS,
    mundo_id: Optional[str] = None,
    versao_motor: str = "",
    manifesto_conteudo: Optional[Dict[str, Any]] = None,
    motivo: str = "",
    meta_out: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str]:
    """
    Compacta world/ (+ world_nether/ e world_the_end/ quando existirem) junto com metadados
    de motor/manifesto, envia para backups/{mundo_id}/ no Google Drive via Rclone e aplica
    rotação FIFO mantendo no máximo 5 backups mais recentes.
    """
    if not os.path.isdir(world_dir):
        return False, "Pasta 'world' local não encontrada. Baixe o mundo antes de fazer backup."

    nome_zip = gerar_nome_backup()
    # Se já existir um backup no mesmo minuto, inclui segundos para evitar sobrescrever
    ok_list, existentes, _ = listar_backups(rclone_exe, rclone_conf_path, codigo_servidor, mundo_id=mundo_id)
    if ok_list and any(b["filename"] == nome_zip for b in existentes):
        nome_zip = datetime.now().strftime("world_%Y-%m-%d_%H-%M-%S.zip")

    remote_base = _remote_backups_dir(codigo_servidor, mundo_id)
    with tempfile.TemporaryDirectory() as tmp_dir:
        caminho_zip = os.path.join(tmp_dir, nome_zip)

        if callback_status:
            callback_status("Compactando mundo e configuração do motor...", "orange")
        ok_zip, res_zip = criar_zip_mundo(
            world_dir,
            caminho_zip,
            versao_motor=versao_motor,
            mundo_id=mundo_id or "",
            manifesto_conteudo=manifesto_conteudo,
            motivo=motivo,
        )
        if not ok_zip:
            return False, res_zip

        if meta_out is not None:
            meta_out.update(ler_meta_backup_zip(caminho_zip))
            meta_out["filename"] = nome_zip

        if callback_status:
            callback_status(f"Enviando backup {nome_zip} para o Google Drive...", "orange")
        remote_file = f"{remote_base}/{nome_zip}"
        cmd_upload = [
            rclone_exe,
            "copyto",
            caminho_zip,
            remote_file,
            "--config", rclone_conf_path,
        ]
        try:
            proc = subprocess.run(
                cmd_upload, capture_output=True, text=True, **_subprocess_kwargs()
            )
            if proc.returncode != 0:
                return False, f"Falha no upload do backup: {(proc.stderr or '').strip()}"
        except Exception as e:
            return False, f"Erro ao enviar backup via Rclone: {e}"

    if callback_status:
        callback_status("Aplicando rotação de backups (máx. 5)...", "orange")
    aplicar_rotacao_fifo(
        rclone_exe, rclone_conf_path, codigo_servidor, max_backups=max_backups, mundo_id=mundo_id
    )
    return True, f"Backup '{formatar_nome_backup(nome_zip)}' criado com sucesso."


def restaurar_backup(
    rclone_exe: str,
    rclone_conf_path: str,
    codigo_servidor: str,
    nome_arquivo: str,
    world_dir: str,
    callback_status: Optional[Callable[[str, str], None]] = None,
    mundo_id: Optional[str] = None,
    retornar_meta: bool = False,
):
    """
    Baixa o backup .zip escolhido da nuvem, substitui world/ (+ world_nether/ e world_the_end/
    quando presentes) localmente e sincroniza tudo de volta para mundos/{mundo_id}/ no Drive.
    Se retornar_meta=True, retorna (ok, msg, meta_dict).
    """
    remote_file = f"{_remote_backups_dir(codigo_servidor, mundo_id)}/{nome_arquivo}"
    remote_world_base = _remote_world_base_dir(codigo_servidor, mundo_id)
    server_dir = os.path.dirname(os.path.abspath(world_dir))
    meta: Dict[str, Any] = {}

    with tempfile.TemporaryDirectory() as tmp_dir:
        caminho_zip = os.path.join(tmp_dir, os.path.basename(nome_arquivo))

        if callback_status:
            callback_status(f"Baixando backup {nome_arquivo}...", "orange")
        cmd_dl = [
            rclone_exe,
            "copyto",
            remote_file,
            caminho_zip,
            "--config", rclone_conf_path,
        ]
        try:
            proc = subprocess.run(
                cmd_dl, capture_output=True, text=True, **_subprocess_kwargs()
            )
            if proc.returncode != 0:
                err_msg = f"Falha ao baixar backup: {(proc.stderr or '').strip()}"
                return (False, err_msg, {}) if retornar_meta else (False, err_msg)
        except Exception as e:
            err_msg = f"Erro ao baixar backup: {e}"
            return (False, err_msg, {}) if retornar_meta else (False, err_msg)

        if callback_status:
            callback_status("Extraindo backup e lendo metadados do motor...", "orange")
        ok_ext, msg_ext, meta = extrair_backup_completo(caminho_zip, world_dir)
        if not ok_ext:
            return (False, msg_ext, {}) if retornar_meta else (False, msg_ext)

    if callback_status:
        callback_status("Sincronizando mundo restaurado para a nuvem...", "orange")
    pastas_restauradas = meta.get("pastas_restauradas") or ["world"]
    for pasta_w in pastas_restauradas:
        local_w = os.path.join(server_dir, pasta_w)
        if os.path.isdir(local_w):
            ok_push = rclone_push(rclone_exe, rclone_conf_path, local_w, f"{remote_world_base}/{pasta_w}")
            if not ok_push:
                err_msg = f"Mundo restaurado localmente, mas falhou ao enviar '{pasta_w}' para o Google Drive."
                return (False, err_msg, meta) if retornar_meta else (False, err_msg)

    # Se o backup não tem world_nether/world_the_end (ex: backup Vanilla/Fabric), limpa eventuais restos no Drive
    for pasta_extra in ("world_nether", "world_the_end"):
        if pasta_extra not in pastas_restauradas:
            cmd_purge = [
                rclone_exe, "purge", f"{remote_world_base}/{pasta_extra}",
                "--config", rclone_conf_path,
            ]
            try:
                subprocess.run(cmd_purge, capture_output=True, text=True, **_subprocess_kwargs())
            except Exception:
                pass

    ok_msg = f"Backup '{formatar_nome_backup(nome_arquivo)}' restaurado com sucesso."
    return (True, ok_msg, meta) if retornar_meta else (True, ok_msg)
