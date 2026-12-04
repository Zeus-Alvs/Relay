import logging
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

from rclone_sync import CREATE_NO_WINDOW, rclone_push

logger = logging.getLogger(__name__)

MAX_BACKUPS = 5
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


def criar_zip_mundo(world_dir: str, destino_zip: str) -> Tuple[bool, str]:
    """Compacta apenas a pasta world/ em um arquivo .zip."""
    if not os.path.isdir(world_dir):
        return False, "Pasta 'world' não encontrada localmente."

    try:
        os.makedirs(os.path.dirname(destino_zip), exist_ok=True)
        with zipfile.ZipFile(destino_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for raiz, _, arquivos in os.walk(world_dir):
                for arq in arquivos:
                    caminho_completo = os.path.join(raiz, arq)
                    caminho_rel = os.path.relpath(caminho_completo, world_dir)
                    zf.write(caminho_completo, arcname=caminho_rel)
        return True, destino_zip
    except Exception as e:
        logger.error(f"Erro ao compactar pasta world: {e}")
        return False, f"Erro ao compactar o mundo: {e}"


def extrair_zip_mundo(origem_zip: str, world_dir: str) -> Tuple[bool, str]:
    """Substitui a pasta world/ local pelo conteúdo do backup .zip de forma segura."""
    if not os.path.isfile(origem_zip):
        return False, "Arquivo de backup não encontrado."

    parent_dir = os.path.dirname(os.path.abspath(world_dir))
    os.makedirs(parent_dir, exist_ok=True)
    pasta_temp = os.path.join(parent_dir, "_world_restore_tmp")

    try:
        if os.path.exists(pasta_temp):
            shutil.rmtree(pasta_temp, ignore_errors=True)
        os.makedirs(pasta_temp, exist_ok=True)

        with zipfile.ZipFile(origem_zip, "r") as zf:
            # Proteção contra Zip Slip
            for member in zf.infolist():
                target = os.path.abspath(os.path.join(pasta_temp, member.filename))
                if not target.startswith(os.path.abspath(pasta_temp) + os.sep) and target != os.path.abspath(pasta_temp):
                    raise ValueError(f"Entrada inválida no zip: {member.filename}")
            zf.extractall(pasta_temp)

        if os.path.exists(world_dir):
            shutil.rmtree(world_dir)
        os.rename(pasta_temp, world_dir)
        return True, "Mundo restaurado localmente."
    except Exception as e:
        logger.error(f"Erro ao extrair backup do mundo: {e}")
        if os.path.exists(pasta_temp):
            shutil.rmtree(pasta_temp, ignore_errors=True)
        return False, f"Erro ao extrair backup: {e}"


def _remote_backups_dir(codigo_servidor: str, mundo_id: Optional[str] = None) -> str:
    base = f"gdrive:Minecraft/Servidores/{codigo_servidor}/backups"
    if mundo_id:
        return f"{base}/{mundo_id}"
    return base


def _remote_world_dir(codigo_servidor: str, mundo_id: Optional[str] = None) -> str:
    if mundo_id:
        return f"gdrive:Minecraft/Servidores/{codigo_servidor}/mundos/{mundo_id}/world"
    return f"gdrive:Minecraft/Servidores/{codigo_servidor}/world"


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
) -> Tuple[bool, str]:
    """
    Compacta apenas a pasta world/, envia para backups/{mundo_id}/ no Google Drive via Rclone
    e aplica rotação FIFO mantendo no máximo 5 backups mais recentes.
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
            callback_status("Compactando pasta world/...", "orange")
        ok_zip, res_zip = criar_zip_mundo(world_dir, caminho_zip)
        if not ok_zip:
            return False, res_zip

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
) -> Tuple[bool, str]:
    """
    Baixa o backup .zip escolhido da nuvem, substitui world/ local e sincroniza
    a pasta world/ restaurada de volta ao Google Drive em mundos/{mundo_id}/world.
    """
    remote_file = f"{_remote_backups_dir(codigo_servidor, mundo_id)}/{nome_arquivo}"
    remote_world = _remote_world_dir(codigo_servidor, mundo_id)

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
                return False, f"Falha ao baixar backup: {(proc.stderr or '').strip()}"
        except Exception as e:
            return False, f"Erro ao baixar backup: {e}"

        if callback_status:
            callback_status("Extraindo backup na pasta world/...", "orange")
        ok_ext, msg_ext = extrair_zip_mundo(caminho_zip, world_dir)
        if not ok_ext:
            return False, msg_ext

    if callback_status:
        callback_status("Sincronizando mundo restaurado para a nuvem...", "orange")
    ok_push = rclone_push(rclone_exe, rclone_conf_path, world_dir, remote_world)
    if not ok_push:
        return False, "Mundo restaurado localmente, mas falhou ao enviar para o Google Drive."

    return True, f"Backup '{formatar_nome_backup(nome_arquivo)}' restaurado com sucesso."
