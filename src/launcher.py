import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog
import threading
import atexit
import os
import sys
import json
import shutil
import math
import subprocess
import time
from datetime import datetime
import ctypes
import re
from dotenv import load_dotenv

import pystray
from PIL import Image, ImageDraw

from auth_manager import limpar_sessao, get_db_base_url
from mente_coletiva import (executar_ciclo_host, release_firebase_lock, encerrar_host_local, 
                            sair_do_relay, deletar_mundo_local, sincronizacao_manual,
                            sincronizar_server_properties_push, listar_backups_servidor,
                            criar_backup_servidor, restaurar_backup_servidor,
                            trocar_motor_servidor)
from gestor_banco import (cadastrar_usuario, fazer_login, fazer_login_google,
                          restaurar_sessao, recuperar_senha,
                          alternar_fila, obter_dados_cluster, 
                          obter_servidores_do_usuario, criar_servidor, resgatar_convite, 
                          deletar_servidor, sair_do_servidor, obter_usuarios_servidor,
                          expulsar_membro, promover_admin, definir_cargo_membro,
                          atualizar_tailscale_key, obter_duckdns_domain,
                          obter_manifesto_conteudo, salvar_itens_manifesto,
                          remover_item_manifesto, registrar_log_atividade,
                          obter_logs_atividade)
from engine_manager import MOTORES_SUPORTADOS, listar_versoes
from world_manager import (TIPOS_MUNDO_UI, LABEL_PARA_LEVEL_TYPE, LEVEL_TYPE_PARA_LABEL,
                           obter_mundos_servidor, criar_mundo_servidor,
                           ativar_mundo_servidor, limpar_pastas_mundo_local,
                           avaliar_risco_troca_motor)
from mod_manager import (parse_motor_info, buscar_modrinth_paginado,
                         tipos_permitidos_para_motor,
                         resolver_dependencias_recursivo, extrair_modpack_mrpack,
                         exportar_manifesto_para_mrpack)
from minecraft_sync import (obter_pasta_minecraft, salvar_pasta_minecraft,
                            restaurar_perfil_original)
from server_executor import (registrar_listener_console, remover_listener_console,
                             obter_historico_console, enviar_comando_servidor,
                             servidor_local_esta_rodando)
from ui_theme import (THEME, font as ui_font, criar_banner_gradiente, carregar_logo_app,
                      aplicar_focus_ring, aplicar_hover_card, criar_card, criar_input,
                      criar_option_menu, criar_switch, criar_botao, estilizar_modal)

if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
    BASE_DIR = os.path.dirname(CURRENT_DIR)

DOTENV_PATH = os.path.join(BASE_DIR, "config", ".env")
SESSION_FILE = os.path.join(BASE_DIR, "config", "session.json")
try:
    load_dotenv(dotenv_path=DOTENV_PATH, encoding="utf-8-sig", override=True)
except Exception:
    pass

DB_URL = get_db_base_url()

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

class RelayLauncher(ctk.CTk):
    def __init__(self):
        super().__init__()
        # Intercepta o fecho da janela para restaurar .minecraft com segurança ou ir para a bandeja
        self.protocol("WM_DELETE_WINDOW", self.ao_fechar_janela)
        atexit.register(lambda: restaurar_perfil_original(BASE_DIR))

        self.title("Relay")
        self.configure(fg_color=THEME["bg_app"])
        self.geometry("430x560")
        self.resizable(False, True)
        self.minsize(420, 520)

        # Força o Windows a usar o nosso ícone na barra de tarefas em vez do ícone do Python
        try:
            myappid = 'minetec.relay.launcher.1'
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
        except Exception: pass

        try:
            # Em modo frozen (.exe), o ícone fica na raiz (BASE_DIR) via Inno Setup
            # Em modo dev, fica na pasta src (CURRENT_DIR)
            if getattr(sys, 'frozen', False):
                icon_path = os.path.join(BASE_DIR, "relay_ico.ico")
            else:
                icon_path = os.path.join(CURRENT_DIR, "relay_ico.ico")
            if os.path.exists(icon_path):
                self.iconbitmap(icon_path)
        except Exception as e:
            print(f"[Aviso] Falha ao carregar icone da janela: {e}")

        # Não abre o tailscale-ipn.exe (GUI) para evitar popups/abas de login;
        # a VPN é controlada silenciosamente via CLI (tailscale.exe) em network_routing.py.

        self.is_running = False
        self.logged_uid = ""
        self.logged_name = ""
        self.logged_email = ""
        self.servidor_atual = ""
        self.versao_atual = ""
        self.duckdns_atual = ""
        self.cargo_atual = "membro"
        self.na_fila = False
        self.host_atual = ""
        self.estado_cluster_atual = "OFFLINE"
        self._acao_otimista_ate = 0.0
        self._radar_stop_event = None
        self._radar_thread = None
        self._janela_console = None
        self.nome_servidor_atual = ""
        self._versao_req_seq = 0
        
        self.tray_icon = None
        self.is_hidden = False

        # ==========================================
        # SETUP DO OVERLAY (PÍLULA FLUTUANTE - tkinter puro)
        # ==========================================
        self.overlay = tk.Toplevel(self)
        self.overlay.overrideredirect(True)
        self.overlay.attributes("-topmost", True)

        # Cor-chave para transparência (cor que o Windows torna invisível)
        self._cor_transparente = "#010101"
        self.overlay.configure(bg=self._cor_transparente)
        self.overlay.attributes("-transparentcolor", self._cor_transparente)

        # Calcula posição absoluta: canto superior esquerdo
        ov_w, ov_h = 140, 42
        self._ov_x = 20
        self._ov_y = 20

        # Posiciona FORA da tela para mapear sem flash visível
        self.overlay.geometry(f"{ov_w}x{ov_h}+-9999+-9999")
        self.overlay.update()  # Força criação do handle Win32

        # Agora desvincula do parent via Win32 (o handle já existe)
        self._desvincular_overlay_win32()
        self.overlay.withdraw()

        # Seta a posição real para quando for exibido
        self.overlay.geometry(f"{ov_w}x{ov_h}+{self._ov_x}+{self._ov_y}")

        # Widgets do overlay (fundo transparente, só a bolinha e o texto ficam visíveis)
        frame_overlay = tk.Frame(self.overlay, bg=self._cor_transparente, bd=0)
        frame_overlay.pack(fill="both", expand=True)

        self.canvas_dot = tk.Canvas(frame_overlay, width=16, height=16, bg=self._cor_transparente, highlightthickness=0)
        self.canvas_dot.pack(side="left", padx=(15, 5), pady=12)
        self.dot_id = self.canvas_dot.create_oval(2, 2, 14, 14, fill="gray", outline="")

        self.lbl_overlay_text = tk.Label(frame_overlay, text="---", font=("Segoe UI", 11, "bold"), fg="white", bg=self._cor_transparente)
        self.lbl_overlay_text.pack(side="left", padx=(0, 15))

        self.blink_state = False
        self.blink_color = "gray"
        self.overlay_blinking = False

        self.var_overlay_ativo = ctk.BooleanVar(value=True)
        self.google_icon = self._criar_icone_google()
        self.app_logo = carregar_logo_app(BASE_DIR, CURRENT_DIR if not getattr(sys, 'frozen', False) else None, size=42)
        self.app_logo_sm = carregar_logo_app(BASE_DIR, CURRENT_DIR if not getattr(sys, 'frozen', False) else None, size=22)
        self.welcome_banner = criar_banner_gradiente(374, 120, cor_inicio=(13, 27, 56), cor_fim=(10, 54, 96), radius=12)
        self._pulse_state = False
        self._pulse_colors = None
        self._pulse_job = None

        self.frame_welcome = ctk.CTkFrame(self, fg_color="transparent")
        self.frame_register = ctk.CTkFrame(self, fg_color="transparent")
        self.frame_login = ctk.CTkFrame(self, fg_color="transparent")
        self.frame_hub = ctk.CTkFrame(self, fg_color="transparent")
        self.frame_create_server = ctk.CTkScrollableFrame(
            self, fg_color="transparent",
            scrollbar_button_color=THEME["border_subtle"],
            scrollbar_button_hover_color=THEME["border_strong"],
        )
        self.frame_join_server = ctk.CTkFrame(self, fg_color="transparent")
        self.frame_dashboard = ctk.CTkScrollableFrame(
            self, fg_color="transparent",
            scrollbar_button_color=THEME["border_subtle"],
            scrollbar_button_hover_color=THEME["border_strong"],
        )

        self.build_welcome_screen()
        self.build_register_screen()
        self.build_login_screen()
        self.build_hub_screen()
        self.build_create_server_screen()
        self.build_join_server_screen()
        self.build_dashboard_screen()

        # Inicia background tasks
        threading.Thread(target=self.iniciar_tray, daemon=True).start()
        
        # Loop nativo seguro
        self.after(2000, self.loop_verificacao_overlay)
        
        self.check_saved_session()
        self.after(150, self._garantir_janela_visivel)

    def _criar_icone_google(self):
        """Gera o ícone 'G' colorido do Google em alta resolução (sem arquivos externos)."""
        try:
            size = 96
            img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            pad = 10
            bbox = [pad, pad, size - pad, size - pad]
            w = 18

            # Arcos oficiais do G do Google (0° = 3h, sentido horário no Pillow)
            draw.arc(bbox, start=215, end=322, fill="#EA4335", width=w)  # Vermelho (topo)
            draw.arc(bbox, start=140, end=218, fill="#FBBC05", width=w)  # Amarelo (esquerda)
            draw.arc(bbox, start=42, end=143, fill="#34A853", width=w)   # Verde (base)
            draw.arc(bbox, start=355, end=45, fill="#4285F4", width=w)   # Azul (direita-base)
            # Barra horizontal do G
            mid_y = size // 2
            draw.rectangle([size // 2 - 2, mid_y - (w // 2), size - pad - 1, mid_y + (w // 2) - 1], fill="#4285F4")

            img_small = img.resize((18, 18), Image.Resampling.LANCZOS)
            return ctk.CTkImage(light_image=img_small, dark_image=img_small, size=(18, 18))
        except Exception:
            return None

    def _garantir_janela_visivel(self):
        if not self.is_hidden:
            self.deiconify()
            self.lift()
            self.focus_force()

    def show_frame(self, frame):
        for f in (self.frame_welcome, self.frame_register, self.frame_login, 
                  self.frame_hub, self.frame_create_server, self.frame_join_server, self.frame_dashboard):
            f.pack_forget()
        if hasattr(self, 'lbl_reg_status'): self.lbl_reg_status.configure(text="")
        if hasattr(self, 'lbl_log_status'): self.lbl_log_status.configure(text="")
        frame.pack(pady=10, padx=12, fill="both", expand=True)

    # ==========================================
    # RADAR EM TEMPO REAL POR ABA (3 SEGUNDOS)
    # ==========================================
    def iniciar_radar_servidor(self, codigo):
        """Inicia thread leve de leitura periódica (3s) exclusiva da aba do servidor."""
        self.parar_radar_servidor()
        stop_event = threading.Event()
        self._radar_stop_event = stop_event
        self._radar_thread = threading.Thread(
            target=self._loop_radar_servidor,
            args=(codigo, stop_event),
            daemon=True,
        )
        self._radar_thread.start()

    def parar_radar_servidor(self):
        """Encerra a thread de leitura periódica ao sair da aba do servidor."""
        if self._radar_stop_event is not None:
            self._radar_stop_event.set()
            self._radar_stop_event = None

    def _loop_radar_servidor(self, codigo, stop_event):
        # 1. Busca o domínio DuckDNS imediatamente ao abrir a aba
        dominio = obter_duckdns_domain(DB_URL, codigo)
        if not stop_event.is_set():
            self.after(0, self._atualizar_ip_ui, codigo, dominio)

        # 2. Polling imediato e depois a cada 3 segundos
        while not stop_event.is_set():
            dados = obter_dados_cluster(DB_URL, codigo)
            if stop_event.is_set():
                break

            if dados is not None:
                status = (dados.get("status") or "OFFLINE").upper()
                host = dados.get("host_ativo_ip") or ""
                fila = dados.get("fila") or []
                self.after(0, self._aplicar_estado_radar, codigo, status, host, fila)

            stop_event.wait(3.0)

    def _atualizar_ip_ui(self, codigo, dominio):
        if codigo != self.servidor_atual:
            return
        self.duckdns_atual = dominio
        if dominio:
            endereco = dominio if dominio.endswith(".duckdns.org") else f"{dominio}.duckdns.org"
            self.lbl_ip_endereco.configure(text=endereco, text_color=("gray10", "gray95"))
            self.btn_copiar_ip.configure(state="normal", text="Copiar IP")
        else:
            self.lbl_ip_endereco.configure(text="Endereço não configurado", text_color="gray")
            self.btn_copiar_ip.configure(state="disabled", text="Copiar IP")

    def _aplicar_estado_radar(self, codigo, status_remoto, host, fila):
        if codigo != self.servidor_atual:
            return

        usuario = self.logged_name
        self.estado_cluster_atual = status_remoto
        self.host_atual = host
        self.na_fila = (usuario in fila)

        # 1. Indicador visual de Status do Servidor (Online / Iniciando / Offline)
        if self.is_running:
            texto_atual_status = self.lbl_status.cget("text").upper()
            if "ONLINE" in texto_atual_status:
                self._set_status_badge("Online", THEME["success_text"], pulse=THEME["dot_online"])
            else:
                self._set_status_badge("Iniciando", THEME["warning_text"], pulse=THEME["dot_starting"])
        elif status_remoto == "ONLINE":
            self._set_status_badge("Online", THEME["success_text"], pulse=THEME["dot_online"])
        elif status_remoto == "INICIANDO" or (fila and not host):
            self._set_status_badge("Iniciando", THEME["warning_text"], pulse=THEME["dot_starting"])
        else:
            self._set_status_badge("Offline", THEME["text_muted"], pulse=None)

        # 2. Host Atual
        if host:
            texto_host = f"{host} (você)" if host == usuario else host
            self.lbl_bastao_user.configure(text=texto_host, text_color=THEME["text_primary"])
        elif self.is_running:
            self.lbl_bastao_user.configure(text=f"{usuario} (iniciando...)", text_color=THEME["warning_text"])
        else:
            self.lbl_bastao_user.configure(text="Nenhum host ativo", text_color=THEME["text_muted"])

        # 3. Fila de Espera em tempo real (sempre visível)
        self._renderizar_fila_ui(fila)

        # 4. Controle do botão principal (respeita janela otimista e modo Host)
        if self.is_running or time.time() < self._acao_otimista_ate:
            return

        btn_text = "Conectar / Iniciar Servidor"
        btn_fg = THEME["success"]
        btn_hover = THEME["success_hover"]
        btn_state = "normal"
        cmd = self.acao_entrar_fila
        auto_start = False

        if status_remoto == "ONLINE":
            if host != usuario:
                if usuario in fila:
                    btn_text = "Sair da Fila"
                    btn_fg = THEME["warning"]
                    btn_hover = THEME["warning_hover"]
                    cmd = self.acao_sair_fila
                else:
                    btn_text = "Entrar na Fila"
                    btn_fg = THEME["primary"]
                    btn_hover = THEME["primary_hover"]
                    cmd = self.acao_entrar_fila
        elif status_remoto == "OFFLINE":
            if fila and fila[0] == usuario:
                auto_start = True
            elif fila and fila[0] != usuario:
                btn_text = f"Iniciando com {fila[0]}..."
                btn_fg = THEME["secondary"]
                btn_hover = THEME["secondary"]
                btn_state = "disabled"
                cmd = None

        if cmd:
            self.btn_play.configure(
                text=btn_text, fg_color=btn_fg, hover_color=btn_hover, state=btn_state, command=cmd
            )
        else:
            self.btn_play.configure(
                text=btn_text, fg_color=btn_fg, hover_color=btn_hover, state=btn_state
            )

        if auto_start:
            self.update_ui_status("Sua vez chegou! Assumindo o servidor...", THEME["success_text"])
            self.start_orchestrator()

    def _set_status_badge(self, texto, cor, pulse=None):
        self.lbl_server_dot.configure(text_color=cor)
        self.lbl_server_state.configure(text=texto, text_color=cor)
        if pulse != self._pulse_colors:
            self._pulse_colors = pulse
            if self._pulse_job is not None:
                try:
                    self.after_cancel(self._pulse_job)
                except Exception:
                    pass
                self._pulse_job = None
            if pulse:
                self._animar_pulse_status()

    def _animar_pulse_status(self):
        if not self._pulse_colors or not self.servidor_atual:
            self._pulse_job = None
            return
        self._pulse_state = not self._pulse_state
        cor_atual = self._pulse_colors[1] if self._pulse_state else self._pulse_colors[0]
        try:
            self.lbl_server_dot.configure(text_color=cor_atual)
            self._pulse_job = self.after(700, self._animar_pulse_status)
        except Exception:
            self._pulse_job = None

    def _renderizar_fila_ui(self, fila):
        for w in self.scroll_fila.winfo_children():
            w.destroy()

        qtd = len(fila)
        self.lbl_fila_titulo.configure(text=f"Fila de Espera ({qtd})")

        # Altura enxuta (~50% do anterior): cresce até ~5 usuários e só exibe scrollbar quando excede 5
        if qtd == 0:
            altura_fila = 34
        elif qtd <= 5:
            altura_fila = max(36, qtd * 22 + 8)
        else:
            altura_fila = 112

        try:
            self.scroll_fila.configure(height=altura_fila)
            self.scroll_fila._parent_canvas.configure(height=altura_fila)
            if qtd > 5:
                self.scroll_fila._scrollbar.grid()
            else:
                self.scroll_fila._scrollbar.grid_remove()
        except Exception:
            pass

        if not fila:
            ctk.CTkLabel(
                self.scroll_fila,
                text="Nenhum jogador na fila",
                text_color=THEME["text_muted"],
                font=ui_font(11.5),
            ).pack(pady=4, anchor="w", padx=6)
            return

        for idx, user in enumerate(fila, start=1):
            is_me = (user == self.logged_name)
            texto = f"{idx}.  {user} (você)" if is_me else f"{idx}.  {user}"
            ctk.CTkLabel(
                self.scroll_fila,
                text=texto,
                text_color=THEME["primary_text"] if is_me else THEME["text_primary"],
                font=ui_font(11.5, "bold" if is_me else "normal"),
                anchor="w",
            ).pack(fill="x", padx=6, pady=1)

    def _atualizar_visibilidade_stop(self, visivel, habilitado=False):
        """Exibe o botão Encerrar Servidor somente quando o servidor local está iniciado/online."""
        if not hasattr(self, "btn_stop"):
            return
        if visivel:
            self.btn_stop.configure(state="normal" if habilitado else "disabled")
            if not self.btn_stop.winfo_manager():
                self.btn_stop.pack(pady=(0, 6), fill="x")
        else:
            self.btn_stop.configure(state="disabled")
            if self.btn_stop.winfo_manager():
                self.btn_stop.pack_forget()

    # ==========================================
    # LÓGICA DO WIDGET FLUTUANTE (OVERLAY E LED)
    # ==========================================
    def loop_verificacao_overlay(self):
        """Roda na Thread Principal e garante que o Widget apareça quando minimizado"""
        if self.is_hidden and self.var_overlay_ativo.get(): 
            try:
                # Mostra Host se estiver rodando
                if self.is_running:
                    self.blink_color = "#4CAF50" # Verde Grama
                    self.lbl_overlay_text.configure(text="Host")
                    self.mostrar_overlay()
                # Mostra Fila se estiver na espera
                elif self.na_fila and self.host_atual != self.logged_name:
                    self.blink_color = "#FFA500" # Laranja
                    self.lbl_overlay_text.configure(text="Em Fila")
                    self.mostrar_overlay()
                else:
                    self.esconder_overlay()
            except Exception as e:
                print(f"[OVERLAY ERRO] {e}")
        else:
            self.esconder_overlay() 
            
        self.after(2000, self.loop_verificacao_overlay)

    def _obter_hwnd_overlay(self):
        """Obtém o handle Win32 (HWND) real da janela overlay."""
        try:
            self.overlay.update_idletasks()
            hwnd = self.overlay.winfo_id()
            parent = ctypes.windll.user32.GetParent(hwnd)
            resultado = parent if parent else hwnd
            return resultado
        except Exception:
            return None

    def _desvincular_overlay_win32(self):
        """Remove o vínculo owner/parent do overlay no nível do Windows API."""
        hwnd = self._obter_hwnd_overlay()
        if hwnd:
            try:
                ctypes.windll.user32.SetWindowLongPtrW(hwnd, -8, 0)
                print(f"[OVERLAY] Desvinculado do parent com sucesso (HWND: {hwnd})")
            except Exception as e:
                print(f"[OVERLAY] Falha ao desvincular: {e}")
        else:
            print("[OVERLAY] HWND não encontrado para desvincular!")

    def mostrar_overlay(self):
        # Garante a posição correta e mostra via tkinter
        self.overlay.geometry(f"140x42+{self._ov_x}+{self._ov_y}")
        self.overlay.deiconify()
        self.overlay.update_idletasks()
        self.overlay.lift()
        self.overlay.attributes("-topmost", True)

        # Força visibilidade via Win32 API
        hwnd = self._obter_hwnd_overlay()
        if hwnd:
            try:
                ctypes.windll.user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
                ctypes.windll.user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0053)
            except Exception:
                pass

        if not self.overlay_blinking:
            self.overlay_blinking = True
            self.animar_bolinha()

    def esconder_overlay(self):
        self.overlay.withdraw()
        self.overlay_blinking = False
        try: self.canvas_dot.itemconfig(self.dot_id, fill="gray")
        except Exception: pass

    def animar_bolinha(self):
        if not self.overlay_blinking: return
        self.blink_state = not self.blink_state
        cor_atual = self.blink_color if self.blink_state else self._cor_transparente
        try: self.canvas_dot.itemconfig(self.dot_id, fill=cor_atual)
        except Exception: pass
        self.after(800, self.animar_bolinha)

    def update_ui_status(self, mensagem, cor):
        self.after(0, self._update_ui_status_safe, mensagem, cor)

    def _update_ui_status_safe(self, mensagem, cor):
        self.lbl_status.configure(text=f"Status: {mensagem}", text_color=cor)
        if hasattr(self, 'lbl_overlay_status'):
            self.lbl_overlay_status.configure(text=mensagem, text_color=cor)
            
        # =========================================================
        # A TRAVA DE SEGURANÇA MESTRA DO BOTÃO STOP
        # Só libera quando o log indicar que está "ONLINE"
        # =========================================================
        if self.is_running:
            if "ONLINE" in mensagem.upper():
                self._set_status_badge("Online", THEME["success_text"], pulse=THEME["dot_online"])
                self._atualizar_visibilidade_stop(True, habilitado=True)
                self.btn_play.configure(text="Servidor Online", fg_color=THEME["primary"], state="disabled")
                if hasattr(self, "btn_console"):
                    self.btn_console.configure(state="normal")

    def _aplicar_icone_janela(self, janela):
        try:
            if getattr(sys, 'frozen', False):
                icon_path = os.path.join(BASE_DIR, "relay_ico.ico")
            else:
                icon_path = os.path.join(CURRENT_DIR, "relay_ico.ico")
            if os.path.exists(icon_path):
                # Atraso de 200ms porque o CustomTkinter força o ícone padrão assincronamente ao criar Toplevels
                janela.after(200, lambda: janela.iconbitmap(icon_path))
        except Exception as e:
            print(f"[Aviso] Falha ao carregar icone da sub-janela: {e}")

    # ==========================================
    # LÓGICA DE SYSTEM TRAY (BANDEJA DO SISTEMA)
    # ==========================================
    def gerar_icone_bandeja(self):
        try:
            if getattr(sys, 'frozen', False):
                icon_path = os.path.join(BASE_DIR, "relay_ico.png")
            else:
                icon_path = os.path.join(CURRENT_DIR, "relay_ico.png")
            if os.path.exists(icon_path):
                return Image.open(icon_path)
        except Exception as e:
            print(f"[Aviso] Falha ao carregar icone da bandeja: {e}")
            
        # Fallback se a imagem falhar
        image = Image.new('RGB', (64, 64), color=(31, 83, 141))
        draw = ImageDraw.Draw(image)
        draw.rectangle([16, 16, 48, 48], fill=(255, 255, 255))
        return image

    def iniciar_tray(self):
        menu = pystray.Menu(
            pystray.MenuItem("Abrir Relay", self.acao_restaurar_tray, default=True),
            pystray.MenuItem("Encerrar de Vez", self.acao_encerrar_tray)
        )
        self.tray_icon = pystray.Icon("Relay", self.gerar_icone_bandeja(), "Relay Orchestrator", menu)
        self.tray_icon.run()

    def ao_fechar_janela(self):
        """
        Tratamento de WM_DELETE_WINDOW:
        Minimiza sempre para a bandeja de ícones ocultos (System Tray).
        Para encerrar completamente, o usuário usa 'Encerrar de Vez' na bandeja.
        """
        if not self.is_running and not self.na_fila:
            threading.Thread(target=lambda: restaurar_perfil_original(BASE_DIR), daemon=True).start()
        self.esconder_na_bandeja()

    def esconder_na_bandeja(self):
        """Minimiza com segurança sem matar threads"""
        self.is_hidden = True
        self.withdraw()
        # Verifica o overlay imediatamente após esconder (não espera os 2s do loop)
        self.after(300, self.loop_verificacao_overlay)

    def acao_restaurar_tray(self, icon, item):
        self.after(0, self._restaurar_janela_principal)

    def _restaurar_janela_principal(self):
        self.is_hidden = False
        self.esconder_overlay()
        self.deiconify()
        self.lift()
        self.attributes('-topmost', True)
        self.after(100, lambda: self.attributes('-topmost', False))

    def acao_encerrar_tray(self, icon, item):
        icon.stop() 
        self.tray_icon = None
        self.after(0, self.forcar_encerramento)

    # ==========================================
    # CONTROLO DE ESTADO (ENTRAR E PARAR) E FILA
    # ==========================================
    def acao_entrar_fila(self):
        # Feedback otimista imediato na UI antes da sincronização com Firebase
        self._acao_otimista_ate = time.time() + 4.0
        if self.estado_cluster_atual == "ONLINE":
            self.btn_play.configure(state="disabled", text="Entrando na fila...", fg_color="#52525b")
            self.update_ui_status("Conectando VPN e sincronizando mods...", "#1f538d")
        else:
            self._set_status_badge("Iniciando", "#d4a017")
            self.btn_play.configure(state="disabled", text="Iniciando servidor...", fg_color="#52525b")
            self.update_ui_status("Preparando servidor e sincronizando mods...", "#d4a017")
        self.start_orchestrator()

    def acao_sair_fila(self):
        self._acao_otimista_ate = time.time() + 4.0
        self.na_fila = False
        self.btn_play.configure(state="disabled", text="Saindo da fila...", fg_color="#52525b")
        self.update_ui_status("Saindo da fila e restaurando .minecraft...", "gray")
        usuario = self.logged_name
        codigo = self.servidor_atual

        def _worker_sair():
            sair_do_relay(usuario, codigo)
            self.after(0, self._pos_sair_fila)

        threading.Thread(target=_worker_sair, daemon=True).start()

    def _pos_sair_fila(self):
        self._acao_otimista_ate = 0.0
        self.update_ui_status("Você saiu da fila. Pasta .minecraft restaurada.", "gray")

    def start_orchestrator(self):
        """TRAVA TUDO no início do processo"""
        self.is_running = True
        self.btn_play.configure(state="disabled", text="Iniciando...", fg_color=THEME["secondary"])
        self._atualizar_visibilidade_stop(False)
        if self.estado_cluster_atual != "ONLINE":
            self._set_status_badge("Iniciando", THEME["warning_text"], pulse=THEME["dot_starting"])
            self.lbl_bastao_user.configure(text=f"{self.logged_name} (iniciando...)", text_color=THEME["warning_text"])
        threading.Thread(target=self.run_daemon_background, args=(self.logged_name, self.servidor_atual), daemon=True).start()

    def run_daemon_background(self, usuario, codigo):
        executar_ciclo_host(usuario, codigo, callback_status=self.update_ui_status)
        self.after(0, self.reset_ui_after_teardown)

    def stop_orchestrator(self):
        """TRAVA TUDO na hora de parar para evitar duplo clique"""
        self.update_ui_status("Encerrando e salvando mapa...", THEME["warning_text"])
        self._atualizar_visibilidade_stop(True, habilitado=False)
        self.btn_play.configure(state="disabled", text="Encerrando...", fg_color=THEME["secondary"])
        encerrar_host_local()

    def reset_ui_after_teardown(self):
        """DESTRAVA quando o ciclo completo termina e o Java morre"""
        self.is_running = False
        self._acao_otimista_ate = 0.0
        self._atualizar_visibilidade_stop(False)
        if hasattr(self, "btn_console"):
            self.btn_console.configure(state="disabled")
        if self.estado_cluster_atual == "ONLINE" and self.host_atual != self.logged_name:
            self.btn_play.configure(state="normal", text="Sair da Fila", fg_color=THEME["warning"], hover_color=THEME["warning_hover"], command=self.acao_sair_fila)
        else:
            self._set_status_badge("Offline", THEME["text_muted"], pulse=None)
            self.lbl_bastao_user.configure(text="Nenhum host ativo", text_color=THEME["text_muted"])
            self.btn_play.configure(state="normal", text="Conectar / Iniciar Servidor", fg_color=THEME["success"], hover_color=THEME["success_hover"], command=self.acao_entrar_fila)

    # ==========================================
    # RESTANTE DO CÓDIGO (TELAS, LOGIN, ADMIN)
    # ==========================================
    def check_saved_session(self):
        if os.path.exists(SESSION_FILE):
            try:
                with open(SESSION_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                refresh_token = (data.get("refresh_token") or "").strip()
                if refresh_token:
                    email_fb = data.get("email", "")
                    nome_fb = data.get("nome", "")
                    self.show_frame(self.frame_welcome)

                    def _worker_restore():
                        ok, retorno = restaurar_sessao(DB_URL, refresh_token, email_fallback=email_fb, nome_fallback=nome_fb)
                        if ok and isinstance(retorno, dict):
                            def _on_ok():
                                self.save_session(
                                    uid=retorno["uid"],
                                    nome=retorno["nome"],
                                    email=retorno.get("email", email_fb),
                                    refresh_token=retorno.get("refresh_token", refresh_token),
                                )
                                self.lbl_hub_welcome.configure(text=f"Bem-vindo(a), {retorno['nome']}")
                                self.carregar_hub()
                            self.after(0, _on_ok)
                        else:
                            # Sessão expirada ou revogada: remove arquivo antigo
                            try:
                                if os.path.exists(SESSION_FILE):
                                    os.remove(SESSION_FILE)
                            except OSError:
                                pass

                    threading.Thread(target=_worker_restore, daemon=True).start()
                    return
            except Exception:
                pass
        self.show_frame(self.frame_welcome)

    def save_session(self, uid, nome, email="", refresh_token=""):
        os.makedirs(os.path.dirname(SESSION_FILE), exist_ok=True)
        with open(SESSION_FILE, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "uid": uid,
                    "nome": nome,
                    "email": email,
                    "refresh_token": refresh_token,
                },
                f,
                indent=2,
                ensure_ascii=False,
            )
        self.logged_uid = uid
        self.logged_name = nome
        self.logged_email = email

    def do_logout(self):
        self.parar_radar_servidor()
        restaurar_perfil_original(BASE_DIR)
        limpar_sessao()
        if os.path.exists(SESSION_FILE):
            os.remove(SESSION_FILE)
        self.logged_uid = ""
        self.logged_name = ""
        self.logged_email = ""
        self.servidor_atual = ""
        self.versao_atual = ""
        self.duckdns_atual = ""
        self.na_fila = False
        self.show_frame(self.frame_welcome)

    def build_welcome_screen(self):
        # Card principal centralizado com banner gradiente azul/ardósia (sem roxo)
        hero_card = criar_card(self.frame_welcome, corner_radius=14, fg_color=THEME["bg_surface"])
        hero_card.pack(fill="x", padx=6, pady=(20, 12))

        if self.welcome_banner:
            banner_lbl = ctk.CTkLabel(hero_card, text="", image=self.welcome_banner)
            banner_lbl.pack(fill="x", padx=8, pady=(8, 0))
            overlay_brand = ctk.CTkFrame(banner_lbl, fg_color="transparent")
            overlay_brand.place(relx=0.5, rely=0.5, anchor="center")
            if self.app_logo:
                ctk.CTkLabel(overlay_brand, text="", image=self.app_logo).pack(pady=(0, 4))
            ctk.CTkLabel(
                overlay_brand, text="Relay",
                font=ui_font(26, "bold"), text_color=THEME["text_primary"]
            ).pack()
            ctk.CTkLabel(
                overlay_brand, text="Orquestrador Descentralizado de Servidores",
                font=ui_font(11), text_color="#CBD5E1"
            ).pack(pady=(1, 0))
        else:
            if self.app_logo:
                ctk.CTkLabel(hero_card, text="", image=self.app_logo).pack(pady=(20, 4))
            ctk.CTkLabel(
                hero_card, text="Relay",
                font=ui_font(28, "bold"), text_color=THEME["text_primary"]
            ).pack()
            ctk.CTkLabel(
                hero_card, text="Orquestrador Descentralizado de Servidores",
                font=ui_font(11.5), text_color=THEME["text_secondary"]
            ).pack(pady=(2, 10))

        ctk.CTkLabel(
            hero_card,
            text="Revezamento automático de host, sincronização na nuvem e mods integrados via Modrinth.",
            font=ui_font(12), text_color=THEME["text_secondary"],
            wraplength=330, justify="center",
        ).pack(padx=20, pady=(14, 16))

        criar_botao(
            hero_card, text="Criar conta", variant="primary", height=40,
            command=lambda: self.show_frame(self.frame_register)
        ).pack(pady=(0, 8), fill="x", padx=20)

        criar_botao(
            hero_card, text="Fazer Login", variant="secondary", height=40,
            command=lambda: self.show_frame(self.frame_login)
        ).pack(pady=(0, 18), fill="x", padx=20)

        ctk.CTkLabel(
            self.frame_welcome,
            text="Vanilla  ·  Paper  ·  Fabric  ·  Tailscale  ·  Google Drive",
            font=ui_font(10.5), text_color=THEME["text_muted"]
        ).pack(pady=(4, 0))

    def build_register_screen(self):
        card = criar_card(self.frame_register, corner_radius=16, fg_color=THEME["bg_surface"])
        card.pack(fill="x", padx=12, pady=(16, 12))

        ctk.CTkLabel(
            card, text="Criar Conta", font=ui_font(22, "bold"), text_color=THEME["text_primary"]
        ).pack(pady=(22, 2))
        ctk.CTkLabel(
            card, text="Acesse seus servidores e sincronize seu perfil",
            font=ui_font(12), text_color=THEME["text_secondary"]
        ).pack(pady=(0, 16))

        self.reg_nome = criar_input(card, placeholder_text="Nome / Nickname", height=40)
        self.reg_nome.pack(pady=5, fill="x", padx=24)
        self.reg_email = criar_input(card, placeholder_text="E-mail", height=40)
        self.reg_email.pack(pady=5, fill="x", padx=24)
        self.reg_senha = criar_input(card, placeholder_text="Senha (mín. 6 caracteres)", show="*", height=40)
        self.reg_senha.pack(pady=5, fill="x", padx=24)
        self.reg_senha_conf = criar_input(card, placeholder_text="Confirmar Senha", show="*", height=40)
        self.reg_senha_conf.pack(pady=5, fill="x", padx=24)

        self.lbl_reg_status = ctk.CTkLabel(
            card, text="", text_color=THEME["danger_text"], font=ui_font(12), wraplength=340
        )
        self.lbl_reg_status.pack(pady=(6, 4))

        self.btn_reg_submit = criar_botao(
            card, text="Finalizar Cadastro", variant="success", height=42, command=self.do_register
        )
        self.btn_reg_submit.pack(pady=(4, 8), fill="x", padx=24)

        self.btn_reg_google = ctk.CTkButton(
            card,
            text="Continuar com Google",
            image=self.google_icon,
            compound="left",
            height=42,
            corner_radius=10,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            border_width=1,
            border_color=THEME["border_strong"],
            text_color=THEME["text_primary"],
            font=ui_font(13, "bold"),
            command=lambda: self.acao_login_google("register"),
        )
        self.btn_reg_google.pack(pady=(0, 10), fill="x", padx=24)

        criar_botao(
            card, text="Voltar", variant="ghost_borderless", height=36, font_size=12, weight="normal",
            command=lambda: self.show_frame(self.frame_welcome)
        ).pack(pady=(0, 16), fill="x", padx=24)

    def build_login_screen(self):
        card = criar_card(self.frame_login, corner_radius=16, fg_color=THEME["bg_surface"])
        card.pack(fill="x", padx=12, pady=(30, 12))

        ctk.CTkLabel(
            card, text="Acessar o Relay", font=ui_font(22, "bold"), text_color=THEME["text_primary"]
        ).pack(pady=(26, 2))
        ctk.CTkLabel(
            card, text="Entre com sua conta para gerenciar seus servidores",
            font=ui_font(12), text_color=THEME["text_secondary"]
        ).pack(pady=(0, 18))

        self.log_email = criar_input(card, placeholder_text="E-mail", height=42)
        self.log_email.pack(pady=6, fill="x", padx=24)
        self.log_senha = criar_input(card, placeholder_text="Senha", show="*", height=42)
        self.log_senha.pack(pady=6, fill="x", padx=24)
        self.log_senha.bind("<Return>", lambda _e: self.do_login())

        self.lbl_log_status = ctk.CTkLabel(
            card, text="", text_color=THEME["danger_text"], font=ui_font(12), wraplength=340
        )
        self.lbl_log_status.pack(pady=(6, 4))

        self.btn_log_submit = criar_botao(
            card, text="Entrar", variant="primary", height=42, command=self.do_login
        )
        self.btn_log_submit.pack(pady=(4, 8), fill="x", padx=24)

        self.btn_log_google = ctk.CTkButton(
            card,
            text="Continuar com Google",
            image=self.google_icon,
            compound="left",
            height=42,
            corner_radius=10,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            border_width=1,
            border_color=THEME["border_strong"],
            text_color=THEME["text_primary"],
            font=ui_font(13, "bold"),
            command=lambda: self.acao_login_google("login"),
        )
        self.btn_log_google.pack(pady=(0, 8), fill="x", padx=24)

        self.btn_esqueci_senha = criar_botao(
            card, text="Esqueci minha senha", variant="ghost_borderless",
            height=30, font_size=12, weight="normal",
            text_color=THEME["primary_text"],
            command=self.acao_esqueci_senha,
        )
        self.btn_esqueci_senha.pack(pady=(0, 4))

        criar_botao(
            card, text="Voltar", variant="ghost_borderless", height=36, font_size=12, weight="normal",
            command=lambda: self.show_frame(self.frame_welcome)
        ).pack(pady=(0, 18), fill="x", padx=24)

    def build_hub_screen(self):
        # Barra superior estilizada
        frame_header = criar_card(self.frame_hub, corner_radius=12, fg_color=THEME["bg_surface"])
        frame_header.pack(fill="x", pady=(0, 14))

        header_inner = ctk.CTkFrame(frame_header, fg_color="transparent")
        header_inner.pack(fill="x", padx=14, pady=12)

        brand_left = ctk.CTkFrame(header_inner, fg_color="transparent")
        brand_left.pack(side="left", fill="x", expand=True)
        if self.app_logo_sm:
            ctk.CTkLabel(brand_left, text="", image=self.app_logo_sm).pack(side="left", padx=(0, 10))
        self.lbl_hub_welcome = ctk.CTkLabel(
            brand_left, text="Olá, Utilizador",
            font=ui_font(17, "bold"), text_color=THEME["text_primary"], anchor="w"
        )
        self.lbl_hub_welcome.pack(side="left", fill="x")

        criar_botao(
            header_inner, text="Sair", variant="ghost", width=66, height=30, font_size=12,
            command=self.do_logout
        ).pack(side="right")

        ctk.CTkLabel(
            self.frame_hub, text="Meus Servidores",
            font=ui_font(15, "bold"), text_color=THEME["text_primary"]
        ).pack(pady=(2, 8), anchor="w", padx=4)

        self.scroll_servidores = ctk.CTkScrollableFrame(
            self.frame_hub,
            height=260,
            fg_color=THEME["bg_surface"],
            border_width=1,
            border_color=THEME["border_subtle"],
            corner_radius=12,
            scrollbar_button_color=THEME["border_subtle"],
            scrollbar_button_hover_color=THEME["border_strong"],
        )
        self.scroll_servidores.pack(fill="both", expand=True, pady=(0, 10))

        frame_hub_actions = ctk.CTkFrame(self.frame_hub, fg_color="transparent")
        frame_hub_actions.pack(fill="x", pady=(0, 2))
        criar_botao(
            frame_hub_actions, text="Entrar com Código", variant="primary", height=38,
            command=lambda: self.show_frame(self.frame_join_server)
        ).pack(pady=(0, 6), fill="x")
        criar_botao(
            frame_hub_actions, text="Criar Novo Servidor", variant="secondary", height=38,
            command=self.ir_para_criar_servidor
        ).pack(fill="x")

    def ir_para_criar_servidor(self):
        self.show_frame(self.frame_create_server)
        motor_atual = self.combo_motor_tipo.get()
        self._ao_trocar_motor_criar(motor_atual)

    def _ao_trocar_motor_criar(self, motor_escolhido):
        """Busca as versões estáveis do motor escolhido em thread separada."""
        self._versao_req_seq += 1
        req_id = self._versao_req_seq

        self.combo_motor_versao.configure(values=["Carregando..."], state="disabled")
        self.combo_motor_versao.set("Carregando...")

        def _worker():
            try:
                versoes = listar_versoes(motor_escolhido)
            except Exception as e:
                versoes = []
                erro = str(e)
            else:
                erro = ""

            def _aplicar():
                if req_id != self._versao_req_seq:
                    return
                if versoes:
                    self.combo_motor_versao.configure(values=versoes, state="normal")
                    self.combo_motor_versao.set(versoes[0])
                    if self.lbl_create_status.cget("text").startswith("Erro ao buscar versões"):
                        self.lbl_create_status.configure(text="")
                else:
                    self.combo_motor_versao.configure(values=["Erro ao carregar"], state="disabled")
                    self.combo_motor_versao.set("Erro ao carregar")
                    self.lbl_create_status.configure(
                        text=f"Erro ao buscar versões de {motor_escolhido}: {erro or 'sem resultados'}",
                        text_color="red",
                    )

            self.after(0, _aplicar)

        threading.Thread(target=_worker, daemon=True).start()

    def carregar_hub(self):
        self.parar_radar_servidor()
        # Se houver um processo Rclone pendente de autorização, matá-lo
        if hasattr(self, 'rclone_auth_process') and self.rclone_auth_process:
            try:
                self.rclone_auth_process.kill()
            except Exception: pass
            self.rclone_auth_process = None
            self._falha_gerar_token("Geração cancelada.")

        for widget in self.scroll_servidores.winfo_children():
            widget.destroy()
        ctk.CTkLabel(self.scroll_servidores, text="Carregando servidores...", text_color="gray").pack(pady=20)
        self.show_frame(self.frame_hub)

        uid = self.logged_uid
        def _worker_hub():
            servidores = obter_servidores_do_usuario(DB_URL, uid)
            self.after(0, self._renderizar_hub_servidores, servidores)

        threading.Thread(target=_worker_hub, daemon=True).start()

    def _renderizar_hub_servidores(self, servidores):
        for widget in self.scroll_servidores.winfo_children():
            widget.destroy()
        if not servidores:
            ctk.CTkLabel(
                self.scroll_servidores,
                text="Você ainda não participa de nenhum servidor.\nUse um código de convite ou crie um novo abaixo.",
                text_color=THEME["text_muted"],
                font=ui_font(12),
                justify="center",
            ).pack(pady=36)
        else:
            for s in servidores:
                cargo = (s.get("cargo") or "membro").lower()
                if cargo == "admin":
                    badge_fg, badge_txt = THEME["warning_soft"], THEME["warning_text"]
                elif cargo == "editor":
                    badge_fg, badge_txt = THEME["primary_soft"], THEME["primary_text"]
                else:
                    badge_fg, badge_txt = THEME["secondary"], THEME["text_secondary"]

                card = criar_card(self.scroll_servidores, corner_radius=11, fg_color=THEME["bg_card"])
                card.pack(pady=5, padx=4, fill="x")

                row = ctk.CTkFrame(card, fg_color="transparent")
                row.pack(fill="x", padx=12, pady=10)

                col_info = ctk.CTkFrame(row, fg_color="transparent")
                col_info.pack(side="left", fill="x", expand=True)

                ctk.CTkLabel(
                    col_info, text=s["nome"],
                    font=ui_font(14, "bold"), text_color=THEME["text_primary"], anchor="w"
                ).pack(anchor="w")
                ctk.CTkLabel(
                    col_info, text=f"{s.get('versao') or 'Motor não definido'}  ·  #{s['codigo']}",
                    font=ui_font(11), text_color=THEME["text_muted"], anchor="w"
                ).pack(anchor="w", pady=(1, 0))

                right_box = ctk.CTkFrame(row, fg_color="transparent")
                right_box.pack(side="right")

                lbl_cargo = ctk.CTkLabel(
                    right_box,
                    text=cargo.upper(),
                    font=ui_font(10, "bold"),
                    text_color=badge_txt,
                    fg_color=badge_fg,
                    corner_radius=6,
                    padx=8,
                    pady=2,
                )
                lbl_cargo.pack(side="left", padx=(0, 8))

                ctk.CTkLabel(
                    right_box, text="›", font=ui_font(18, "bold"), text_color=THEME["text_muted"]
                ).pack(side="right")

                cmd = lambda cod=s["codigo"], n=s["nome"], c=s["cargo"], v=s["versao"]: self.abrir_dashboard(cod, n, c, v)
                aplicar_hover_card(
                    card,
                    bg_normal=THEME["bg_card"],
                    bg_hover=THEME["bg_card_hover"],
                    border_normal=THEME["border_subtle"],
                    border_hover=THEME["border_focus"],
                    on_click=cmd,
                )

    def abrir_dashboard(self, codigo, nome_servidor, cargo, versao):
        self.servidor_atual = codigo
        self.nome_servidor_atual = nome_servidor
        self.cargo_atual = cargo
        self.versao_atual = versao or ""
        self.duckdns_atual = ""
        self.na_fila = False
        self.host_atual = ""
        self.estado_cluster_atual = "OFFLINE"
        self._acao_otimista_ate = 0.0

        self.lbl_dash_server_name.configure(text=nome_servidor)
        self._atualizar_motor_no_dashboard(versao or "")
        self.btn_codigo_copia.configure(text=f"Código: {codigo}")
        self.lbl_ip_endereco.configure(text="Carregando endereço...", text_color=THEME["text_muted"])
        self.btn_copiar_ip.configure(state="disabled", text="Copiar IP")

        # Estado inicial limpo enquanto a primeira leitura imediata chega do Firebase
        self._set_status_badge("Verificando...", THEME["text_muted"], pulse=None)
        self.lbl_bastao_user.configure(text="Carregando...", text_color=THEME["text_muted"])
        self.lbl_status.configure(text="Status: Sincronizando estado do servidor...", text_color=THEME["text_secondary"])
        self.btn_play.configure(state="disabled", text="Sincronizando...", fg_color=THEME["secondary"])
        self._atualizar_visibilidade_stop(False)
        self._renderizar_fila_ui([])

        if versao and versao != "Vazio":
            def _copiar_motor_bg():
                origem = os.path.join(BASE_DIR, "dependencias", "motores", versao)
                destino = os.path.join(BASE_DIR, "ambiente_teste")
                if not os.path.exists(destino):
                    os.makedirs(destino, exist_ok=True)
                if os.path.exists(origem):
                    try:
                        shutil.copytree(origem, destino, dirs_exist_ok=True)
                    except Exception as e:
                        print(f"[Aviso] Erro a transferir ficheiros: {e}")

            threading.Thread(target=_copiar_motor_bg, daemon=True).start()

        self.show_frame(self.frame_dashboard)
        # Inicia leitura periódica leve (3s, primeira leitura imediata)
        self.iniciar_radar_servidor(codigo)

    def build_create_server_screen(self):
        # Cabeçalho
        hdr = ctk.CTkFrame(self.frame_create_server, fg_color="transparent")
        hdr.pack(fill="x", padx=8, pady=(4, 12))
        criar_botao(
            hdr, text="← Voltar", variant="ghost", width=78, height=30, font_size=12,
            command=self.carregar_hub
        ).pack(side="left")
        ctk.CTkLabel(
            hdr, text="Criar Servidor", font=ui_font(18, "bold"), text_color=THEME["text_primary"]
        ).pack(side="right")

        # Card 1: Identidade e Infraestrutura
        card_infra = criar_card(self.frame_create_server, corner_radius=12, fg_color=THEME["bg_surface"])
        card_infra.pack(fill="x", padx=8, pady=(0, 10))
        ctk.CTkLabel(
            card_infra, text="Identidade e Conexão", font=ui_font(13, "bold"), text_color=THEME["text_primary"]
        ).pack(anchor="w", padx=14, pady=(12, 6))

        self.cs_nome = criar_input(card_infra, placeholder_text="Nome do Servidor", height=38)
        self.cs_nome.pack(pady=4, fill="x", padx=14)
        self.cs_ts = criar_input(card_infra, placeholder_text="Tailscale Auth Key", height=38)
        self.cs_ts.pack(pady=4, fill="x", padx=14)
        self.cs_duckd = criar_input(card_infra, placeholder_text="DuckDNS Domain (ex: omeuserver)", height=38)
        self.cs_duckd.pack(pady=4, fill="x", padx=14)
        self.cs_duckt = criar_input(card_infra, placeholder_text="DuckDNS Token", height=38)
        self.cs_duckt.pack(pady=4, fill="x", padx=14)
        self.cs_rclone = criar_input(card_infra, placeholder_text='Token do Google Drive ({"access_token":...})', height=38)
        self.cs_rclone.pack(pady=4, fill="x", padx=14)

        self.btn_gerar_rclone = criar_botao(
            card_infra, text="Autorizar Google Drive Automaticamente",
            variant="warning", height=36, font_size=12, command=self.acao_gerar_rclone_token
        )
        self.btn_gerar_rclone.pack(pady=(4, 14), fill="x", padx=14)

        # Card 2: Motor e Versão
        card_motor = criar_card(self.frame_create_server, corner_radius=12, fg_color=THEME["bg_surface"])
        card_motor.pack(fill="x", padx=8, pady=(0, 10))
        ctk.CTkLabel(
            card_motor, text="Motor do Servidor", font=ui_font(13, "bold"), text_color=THEME["text_primary"]
        ).pack(anchor="w", padx=14, pady=(12, 6))

        frame_m = ctk.CTkFrame(card_motor, fg_color="transparent")
        frame_m.pack(pady=(2, 4), fill="x", padx=14)
        ctk.CTkLabel(frame_m, text="Motor:", font=ui_font(12), text_color=THEME["text_secondary"]).pack(side="left")
        self.combo_motor_tipo = criar_option_menu(
            frame_m, values=list(MOTORES_SUPORTADOS), command=self._ao_trocar_motor_criar, width=190
        )
        self.combo_motor_tipo.set("Paper")
        self.combo_motor_tipo.pack(side="right")

        frame_v = ctk.CTkFrame(card_motor, fg_color="transparent")
        frame_v.pack(pady=(4, 14), fill="x", padx=14)
        ctk.CTkLabel(frame_v, text="Versão:", font=ui_font(12), text_color=THEME["text_secondary"]).pack(side="left")
        self.combo_motor_versao = criar_option_menu(
            frame_v, values=["Carregando..."], state="disabled", width=190
        )
        self.combo_motor_versao.pack(side="right")

        # Card 3: Configuração do 1º Mundo
        frame_mundo = criar_card(self.frame_create_server, corner_radius=12, fg_color=THEME["bg_surface"])
        frame_mundo.pack(pady=(0, 10), fill="x", padx=8)
        ctk.CTkLabel(
            frame_mundo, text="Configuração do 1º Mundo",
            font=ui_font(13, "bold"), text_color=THEME["text_primary"]
        ).pack(anchor="w", padx=14, pady=(12, 6))

        self.cs_mundo_nome = criar_input(frame_mundo, placeholder_text="Nome do Mundo", height=36)
        self.cs_mundo_nome.insert(0, "Temporada 1")
        self.cs_mundo_nome.pack(pady=4, fill="x", padx=14)

        self.cs_mundo_seed = criar_input(frame_mundo, placeholder_text="Seed (deixe vazio para aleatória)", height=36)
        self.cs_mundo_seed.pack(pady=4, fill="x", padx=14)

        row_tipo = ctk.CTkFrame(frame_mundo, fg_color="transparent")
        row_tipo.pack(pady=(6, 4), fill="x", padx=14)
        ctk.CTkLabel(row_tipo, text="Tipo de Mundo:", font=ui_font(12), text_color=THEME["text_secondary"]).pack(side="left")
        self.cs_mundo_tipo = criar_option_menu(
            row_tipo, values=[lbl for lbl, _ in TIPOS_MUNDO_UI], width=190
        )
        self.cs_mundo_tipo.set(TIPOS_MUNDO_UI[0][0])
        self.cs_mundo_tipo.pack(side="right")

        row_sw = ctk.CTkFrame(frame_mundo, fg_color="transparent")
        row_sw.pack(pady=(6, 14), fill="x", padx=14)
        self.var_cs_estruturas = ctk.BooleanVar(value=True)
        criar_switch(row_sw, text="Gerar Estruturas", variable=self.var_cs_estruturas, font_size=11).pack(side="left")
        self.var_cs_hardcore = ctk.BooleanVar(value=False)
        criar_switch(row_sw, text="Hardcore", variable=self.var_cs_hardcore, font_size=11).pack(side="right")

        self.lbl_create_status = ctk.CTkLabel(
            self.frame_create_server, text="", text_color=THEME["danger_text"], font=ui_font(12), wraplength=360
        )
        self.lbl_create_status.pack(pady=(2, 6))

        self.btn_criar_servidor = criar_botao(
            self.frame_create_server, text="Criar e Gerar Convite", variant="success", height=42,
            command=self.acao_criar_servidor
        )
        self.btn_criar_servidor.pack(pady=(0, 8), fill="x", padx=8)

    def build_join_server_screen(self):
        card = criar_card(self.frame_join_server, corner_radius=16, fg_color=THEME["bg_surface"])
        card.pack(fill="x", padx=12, pady=(50, 12))

        ctk.CTkLabel(
            card, text="Resgatar Convite", font=ui_font(22, "bold"), text_color=THEME["text_primary"]
        ).pack(pady=(28, 4))
        ctk.CTkLabel(
            card, text="Digite o código de 6 dígitos enviado pelo administrador",
            font=ui_font(12), text_color=THEME["text_secondary"], wraplength=320, justify="center"
        ).pack(pady=(0, 20))

        self.js_codigo = criar_input(
            card, placeholder_text="ABC123", height=52, justify="center",
            font_obj=ui_font(20, "bold", mono=True)
        )
        self.js_codigo.pack(pady=8, fill="x", padx=28)

        self.lbl_join_status = ctk.CTkLabel(
            card, text="", text_color=THEME["danger_text"], font=ui_font(12)
        )
        self.lbl_join_status.pack(pady=(4, 6))

        criar_botao(
            card, text="Vincular à Conta", variant="success", height=44,
            command=self.acao_resgatar_convite
        ).pack(pady=(4, 10), fill="x", padx=28)
        criar_botao(
            card, text="Voltar", variant="ghost", height=38, font_size=12,
            command=self.carregar_hub
        ).pack(pady=(0, 24), fill="x", padx=28)

    def build_dashboard_screen(self):
        # Cabeçalho superior compacto
        frame_header = ctk.CTkFrame(self.frame_dashboard, fg_color="transparent")
        frame_header.pack(fill="x", pady=(0, 4))
        criar_botao(
            frame_header, text="← Hub", variant="ghost", width=68, height=28, font_size=11.5,
            command=self.voltar_para_hub
        ).pack(side="left")
        self.lbl_dash_server_name = ctk.CTkLabel(
            frame_header, text="Carregando...",
            font=ui_font(16.5, "bold"), text_color=THEME["text_primary"]
        )
        self.lbl_dash_server_name.pack(side="right")

        # Linha de metadados (Motor + Código de Convite clicável)
        frame_meta = ctk.CTkFrame(self.frame_dashboard, fg_color="transparent")
        frame_meta.pack(fill="x", pady=(0, 6))
        self.lbl_dash_versao = ctk.CTkLabel(
            frame_meta, text="Motor: ...", text_color=THEME["text_secondary"], font=ui_font(11.5)
        )
        self.lbl_dash_versao.pack(side="left")
        self.btn_codigo_copia = ctk.CTkButton(
            frame_meta, text="Código: ---", fg_color=THEME["primary_soft"],
            hover_color="#1D3566", border_width=1, border_color=THEME["border_accent"],
            text_color=THEME["primary_text"], corner_radius=7,
            font=ui_font(10.5, "bold", mono=True), width=110, height=24,
            command=self.copiar_codigo
        )
        self.btn_codigo_copia.pack(side="right")

        # Card de Endereço IP (DuckDNS) + Botão Copiar IP
        frame_ip = criar_card(self.frame_dashboard, corner_radius=11, fg_color=THEME["bg_card"])
        frame_ip.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(
            frame_ip, text="ENDEREÇO DO SERVIDOR",
            font=ui_font(9.5, "bold"), text_color=THEME["text_muted"]
        ).pack(anchor="w", padx=12, pady=(7, 1))
        frame_ip_row = ctk.CTkFrame(frame_ip, fg_color="transparent")
        frame_ip_row.pack(fill="x", padx=12, pady=(0, 8))
        self.lbl_ip_endereco = ctk.CTkLabel(
            frame_ip_row, text="Carregando endereço...",
            font=ui_font(12.5, "bold", mono=True), text_color=THEME["text_primary"], anchor="w"
        )
        self.lbl_ip_endereco.pack(side="left", fill="x", expand=True)
        self.btn_copiar_ip = criar_botao(
            frame_ip_row, text="Copiar IP", variant="primary", width=86, height=28,
            font_size=11.5, state="disabled", command=self.copiar_ip_servidor
        )
        self.btn_copiar_ip.pack(side="right", padx=(8, 0))
        aplicar_hover_card(frame_ip)

        # Card de Status em Tempo Real + Host Atual
        frame_estado = criar_card(self.frame_dashboard, corner_radius=11, fg_color=THEME["bg_card"])
        frame_estado.pack(fill="x", pady=(0, 6))

        frame_status_row = ctk.CTkFrame(frame_estado, fg_color="transparent")
        frame_status_row.pack(fill="x", padx=12, pady=(8, 3))
        ctk.CTkLabel(
            frame_status_row, text="Status do Servidor",
            font=ui_font(11.5), text_color=THEME["text_secondary"]
        ).pack(side="left")
        frame_badge = ctk.CTkFrame(frame_status_row, fg_color="transparent")
        frame_badge.pack(side="right")
        self.lbl_server_dot = ctk.CTkLabel(
            frame_badge, text="●", font=ui_font(12), text_color=THEME["text_muted"], width=12
        )
        self.lbl_server_dot.pack(side="left", padx=(0, 4))
        self.lbl_server_state = ctk.CTkLabel(
            frame_badge, text="Offline", font=ui_font(11.5, "bold"), text_color=THEME["text_muted"]
        )
        self.lbl_server_state.pack(side="left")

        ctk.CTkFrame(frame_estado, height=1, fg_color=THEME["border_subtle"]).pack(fill="x", padx=12, pady=1)

        frame_host_row = ctk.CTkFrame(frame_estado, fg_color="transparent")
        frame_host_row.pack(fill="x", padx=12, pady=(3, 8))
        ctk.CTkLabel(
            frame_host_row, text="Host Atual",
            font=ui_font(11.5), text_color=THEME["text_secondary"]
        ).pack(side="left")
        self.lbl_bastao_user = ctk.CTkLabel(
            frame_host_row, text="Nenhum host ativo",
            font=ui_font(11.5, "bold"), text_color=THEME["text_muted"]
        )
        self.lbl_bastao_user.pack(side="right")

        # Card de Fila de Espera em Tempo Real (enxuto: cresce até ~5 jogadores, scroll só se exceder)
        frame_fila_box = criar_card(self.frame_dashboard, corner_radius=11, fg_color=THEME["bg_card"])
        frame_fila_box.pack(fill="x", pady=(0, 6))
        self.lbl_fila_titulo = ctk.CTkLabel(
            frame_fila_box, text="Fila de Espera (0)",
            font=ui_font(11.5, "bold"), text_color=THEME["text_primary"]
        )
        self.lbl_fila_titulo.pack(anchor="w", padx=12, pady=(7, 3))
        self.scroll_fila = ctk.CTkScrollableFrame(
            frame_fila_box, height=34, fg_color=THEME["bg_inner"],
            corner_radius=8, border_width=1, border_color=THEME["border_subtle"],
            scrollbar_button_color=THEME["border_subtle"],
            scrollbar_button_hover_color=THEME["border_strong"],
        )
        self.scroll_fila.pack(fill="x", padx=8, pady=(0, 8))
        try:
            self.scroll_fila._parent_canvas.configure(height=34)
            self.scroll_fila._scrollbar.grid_remove()
        except Exception:
            pass

        # Status operacional + Overlay
        self.lbl_status = ctk.CTkLabel(
            self.frame_dashboard, text="Status: Pronto", text_color=THEME["text_secondary"],
            font=ui_font(11), wraplength=370
        )
        self.lbl_status.pack(pady=(1, 4))

        self.sw_overlay = criar_switch(
            self.frame_dashboard, text="Exibir indicador flutuante (Overlay)",
            variable=self.var_overlay_ativo, font_size=11
        )
        self.sw_overlay.pack(pady=(0, 8))

        # Ações principais
        self.btn_play = criar_botao(
            self.frame_dashboard, text="Conectar / Iniciar Servidor",
            variant="success", height=40, font_size=13, command=self.acao_entrar_fila
        )
        self.btn_play.pack(pady=(0, 6), fill="x")

        # Slot dedicado para o botão Stop (oculto quando o servidor não está rodando localmente)
        self.frame_stop_slot = ctk.CTkFrame(self.frame_dashboard, fg_color="transparent", height=0)
        self.frame_stop_slot.pack(fill="x")
        self.btn_stop = criar_botao(
            self.frame_stop_slot, text="Encerrar Servidor (Stop)",
            variant="danger", height=34, font_size=12, state="disabled",
            command=self.stop_orchestrator
        )

        # Barra em destaque: Gerenciar Conteúdo (Modrinth) + Histórico
        frame_util = ctk.CTkFrame(self.frame_dashboard, fg_color="transparent")
        frame_util.pack(fill="x", pady=(0, 6))
        self.btn_conteudo_dash = criar_botao(
            frame_util, text="Mods e Conteúdo", variant="primary", height=35, font_size=12,
            state="disabled", command=self.abrir_gerenciador_conteudo
        )
        self.btn_conteudo_dash.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.btn_historico = criar_botao(
            frame_util, text="Histórico", variant="secondary", height=35, font_size=12,
            command=self.abrir_historico_atividades
        )
        self.btn_historico.pack(side="right", expand=True, fill="x", padx=(4, 0))

        self.btn_configuracoes = criar_botao(
            self.frame_dashboard, text="Configurações do Servidor",
            variant="ghost", height=33, font_size=12,
            command=self.abrir_janela_configuracoes
        )
        self.btn_configuracoes.pack(pady=(0, 2), fill="x")

    def abrir_janela_configuracoes(self):
        janela_cfg = ctk.CTkToplevel(self)
        estilizar_modal(janela_cfg, self, "Configurações do Servidor", 460, 640, self._aplicar_icone_janela)

        container_cfg = ctk.CTkScrollableFrame(
            janela_cfg, fg_color="transparent",
            scrollbar_button_color=THEME["border_subtle"],
            scrollbar_button_hover_color=THEME["border_strong"],
        )
        container_cfg.pack(fill="both", expand=True, padx=10, pady=10)

        # Verifica se o servidor está rodando (alguém está com o bastão)
        is_server_online = self.estado_cluster_atual == "ONLINE" or self.is_running
        state_if_offline = "disabled" if is_server_online else "normal"

        # Secção: Pasta .minecraft (Isolamento Seguro)
        frame_mc = criar_card(container_cfg, corner_radius=12, fg_color=THEME["bg_surface"])
        frame_mc.pack(pady=(4, 10), fill="x", padx=8)
        ctk.CTkLabel(
            frame_mc, text="Pasta .minecraft (Isolamento de Mods)",
            font=ui_font(12.5, "bold"), text_color=THEME["text_primary"]
        ).pack(anchor="w", padx=14, pady=(12, 2))
        lbl_mc_path = ctk.CTkLabel(
            frame_mc, text=obter_pasta_minecraft(BASE_DIR),
            text_color=THEME["text_muted"], font=ui_font(11, mono=True), wraplength=370, justify="left"
        )
        lbl_mc_path.pack(anchor="w", padx=14, pady=(0, 8))

        def escolher_pasta_mc():
            pasta = filedialog.askdirectory(
                parent=janela_cfg,
                title="Selecione a pasta .minecraft",
                initialdir=obter_pasta_minecraft(BASE_DIR),
            )
            if pasta:
                ok, res = salvar_pasta_minecraft(BASE_DIR, pasta)
                if ok:
                    lbl_mc_path.configure(text=res, text_color=THEME["text_secondary"])
                    self.update_ui_status("Pasta .minecraft atualizada.", THEME["success_text"])

        criar_botao(
            frame_mc, text="Escolher outra pasta .minecraft", variant="secondary", height=32, font_size=12,
            command=escolher_pasta_mc
        ).pack(fill="x", padx=14, pady=(0, 12))

        # Secção: Gestão de Mundo Local & Console do Host
        frame_local = criar_card(container_cfg, corner_radius=12, fg_color=THEME["bg_surface"])
        frame_local.pack(pady=(0, 10), fill="x", padx=8)
        ctk.CTkLabel(
            frame_local, text="Operação Local e Host",
            font=ui_font(12.5, "bold"), text_color=THEME["text_primary"]
        ).pack(anchor="w", padx=14, pady=(12, 8))

        frame_world = ctk.CTkFrame(frame_local, fg_color="transparent")
        frame_world.pack(pady=(0, 8), fill="x", padx=14)
        self.btn_download = criar_botao(
            frame_world, text="Baixar Mundo", variant="warning", height=34, font_size=12,
            state=state_if_offline, command=self.acao_baixar_mundo_manual
        )
        self.btn_download.pack(side="left", expand=True, fill="x", padx=(0, 5))
        criar_botao(
            frame_world, text="Deletar Local", variant="danger_ghost", height=34, font_size=12,
            command=self.acao_deletar_mundo
        ).pack(side="right", expand=True, fill="x", padx=(5, 0))

        eh_host_local = self.is_running and servidor_local_esta_rodando()
        criar_botao(
            frame_local,
            text="Console ao Vivo (Host)",
            variant="secondary",
            height=34,
            font_size=12,
            state="normal" if eh_host_local else "disabled",
            command=self.abrir_console_ao_vivo,
        ).pack(pady=(0, 12), fill="x", padx=14)

        eh_admin = (self.cargo_atual == "admin")
        eh_editor = (self.cargo_atual == "editor")

        if eh_admin or eh_editor:
            frame_gestao = criar_card(
                container_cfg,
                corner_radius=12,
                fg_color=THEME["bg_surface"],
                border_color=THEME["border_accent"] if eh_editor else "#6E4D14",
            )
            frame_gestao.pack(pady=(0, 10), fill="x", padx=8)
            titulo_bloco = "Controles de Administrador" if eh_admin else "Controles de Editor"
            cor_titulo = THEME["warning_text"] if eh_admin else THEME["primary_text"]
            ctk.CTkLabel(
                frame_gestao, text=titulo_bloco, font=ui_font(12.5, "bold"), text_color=cor_titulo
            ).pack(anchor="w", padx=14, pady=(12, 8))

            # Permissões comuns a Admin e Editor
            criar_botao(frame_gestao, text="Mundos (Temporadas)", variant="secondary", height=34, font_size=12, command=self.abrir_gerenciador_mundos).pack(pady=3, fill="x", padx=14)
            criar_botao(frame_gestao, text="Backups do Mundo (Máx. 5)", variant="secondary", height=34, font_size=12, command=self.abrir_gerenciador_backups).pack(pady=3, fill="x", padx=14)
            criar_botao(frame_gestao, text="Editar server.properties", variant="secondary", height=34, font_size=12, state=state_if_offline, command=self.abrir_editor_properties).pack(pady=3, fill="x", padx=14)

            if eh_admin:
                criar_botao(frame_gestao, text="Trocar Motor / Versão", variant="secondary", height=34, font_size=12, state=state_if_offline, command=self.abrir_modal_trocar_motor).pack(pady=3, fill="x", padx=14)
                criar_botao(frame_gestao, text="Abrir Pasta Local do Servidor", variant="secondary", height=34, font_size=12, command=self.acao_abrir_pasta).pack(pady=3, fill="x", padx=14)
                criar_botao(frame_gestao, text="Trocar Auth Key Tailscale", variant="secondary", height=34, font_size=12, command=self.abrir_modal_tailscale).pack(pady=3, fill="x", padx=14)
                criar_botao(frame_gestao, text="Gerir Membros do Servidor", variant="secondary", height=34, font_size=12, command=self.abrir_lista_membros).pack(pady=3, fill="x", padx=14)
                criar_botao(frame_gestao, text="Deletar Servidor (Irreversível)", variant="danger", height=34, font_size=12, state=state_if_offline, command=self.confirmar_delecao_servidor).pack(pady=(8, 12), fill="x", padx=14)
            else:
                ctk.CTkFrame(frame_gestao, height=10, fg_color="transparent").pack()

        # Secção: Recuperação de emergência (Lock + Upload forçado)
        frame_rec = criar_card(container_cfg, corner_radius=12, fg_color=THEME["bg_surface"], border_color="#3D1C22")
        frame_rec.pack(pady=(0, 10), fill="x", padx=8)
        ctk.CTkLabel(
            frame_rec, text="Recuperação de Emergência",
            font=ui_font(12, "bold"), text_color=THEME["danger_text"]
        ).pack(anchor="w", padx=14, pady=(10, 6))
        criar_botao(
            frame_rec, text="Forçar Destravamento do Lock", variant="danger_ghost", height=32, font_size=12,
            command=self.forcar_destravamento
        ).pack(pady=(0, 6 if eh_admin else 12), fill="x", padx=14)
        if eh_admin:
            criar_botao(
                frame_rec,
                text="Forçar Upload de Configs e Mapa (Drive)",
                variant="warning_ghost",
                height=32,
                font_size=12,
                state=state_if_offline,
                command=self.acao_forcar_upload_admin,
            ).pack(pady=(0, 12), fill="x", padx=14)

        if not eh_admin:
            criar_botao(
                container_cfg, text="Sair do Servidor", variant="warning", height=36, font_size=12.5,
                command=self.confirmar_saida_servidor
            ).pack(pady=(4, 12), fill="x", padx=8)

    def _atualizar_motor_no_dashboard(self, nova_versao):
        """Atualiza self.versao_atual, rótulo do motor e botão de conteúdo no Dashboard."""
        self.versao_atual = nova_versao or ""
        if hasattr(self, "lbl_dash_versao"):
            self.lbl_dash_versao.configure(text=f"Motor: {self.versao_atual or 'Não definido'}")
        if hasattr(self, "btn_conteudo_dash"):
            _, loader_srv = parse_motor_info(self.versao_atual)
            if loader_srv == "vanilla":
                txt_conteudo = "Texturas (Modrinth)"
            elif loader_srv in ("paper", "spigot", "purpur", "bukkit", "folia"):
                txt_conteudo = "Plugins e Texturas"
            else:
                txt_conteudo = "Mods e Conteúdo"
            pode_gerenciar = self.cargo_atual in ("admin", "editor")
            self.btn_conteudo_dash.configure(
                text=txt_conteudo,
                state="normal" if pode_gerenciar else "disabled",
                fg_color=THEME["primary"] if pode_gerenciar else THEME["secondary"],
                hover_color=THEME["primary_hover"] if pode_gerenciar else THEME["secondary"],
                text_color="#FFFFFF" if pode_gerenciar else THEME["text_disabled"],
            )

    # ==========================================
    # TROCAR MOTOR / VERSÃO DO SERVIDOR (ADMIN)
    # ==========================================
    def abrir_modal_trocar_motor(self):
        codigo = self.servidor_atual
        if not codigo or self.cargo_atual != "admin":
            return

        janela = ctk.CTkToplevel(self)
        estilizar_modal(
            janela, self,
            f"Trocar Motor / Versão — {self.nome_servidor_atual or codigo}",
            540, 560, self._aplicar_icone_janela
        )

        versao_atual = self.versao_atual or ""
        mc_atual, loader_atual = parse_motor_info(versao_atual)
        motor_inicial = next(
            (m for m in MOTORES_SUPORTADOS if m.lower() == (loader_atual or "").lower()),
            "Fabric" if (loader_atual or "").lower() == "vanilla" else "Paper",
        )

        estado = {"ocupado": False, "req_seq": 0, "qtd_mods": 0}

        ctk.CTkLabel(
            janela, text="Trocar Motor / Versão",
            font=ui_font(18, "bold"), text_color=THEME["text_primary"]
        ).pack(anchor="w", padx=18, pady=(16, 2))
        ctk.CTkLabel(
            janela, text=f"Motor atual: {versao_atual or 'Não definido'}",
            font=ui_font(12), text_color=THEME["text_secondary"]
        ).pack(anchor="w", padx=18, pady=(0, 10))

        # Card de seleção do novo motor e versão
        card_sel = criar_card(janela, corner_radius=12, fg_color=THEME["bg_surface"])
        card_sel.pack(fill="x", padx=18, pady=(0, 10))

        row_m = ctk.CTkFrame(card_sel, fg_color="transparent")
        row_m.pack(fill="x", padx=14, pady=(12, 6))
        ctk.CTkLabel(row_m, text="Novo Motor:", font=ui_font(12), text_color=THEME["text_secondary"]).pack(side="left")
        combo_motor = criar_option_menu(row_m, values=list(MOTORES_SUPORTADOS), width=200)
        combo_motor.set(motor_inicial)
        combo_motor.pack(side="right")

        row_v = ctk.CTkFrame(card_sel, fg_color="transparent")
        row_v.pack(fill="x", padx=14, pady=(4, 12))
        ctk.CTkLabel(row_v, text="Nova Versão:", font=ui_font(12), text_color=THEME["text_secondary"]).pack(side="left")
        combo_versao = criar_option_menu(row_v, values=["Carregando..."], state="disabled", width=200)
        combo_versao.pack(side="right")

        # Card dinâmico de compatibilidade e avisos
        card_aviso = criar_card(janela, corner_radius=12, fg_color=THEME["bg_card"])
        card_aviso.pack(fill="both", expand=True, padx=18, pady=(0, 10))

        lbl_aviso_titulo = ctk.CTkLabel(
            card_aviso, text="Análise de Compatibilidade",
            font=ui_font(13, "bold"), text_color=THEME["text_primary"], anchor="w"
        )
        lbl_aviso_titulo.pack(anchor="w", padx=14, pady=(12, 4))

        scroll_avisos = ctk.CTkScrollableFrame(
            card_aviso, fg_color="transparent", height=160,
            scrollbar_button_color=THEME["border_subtle"],
            scrollbar_button_hover_color=THEME["border_strong"],
        )
        scroll_avisos.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        lbl_status = ctk.CTkLabel(
            janela, text="", text_color=THEME["text_secondary"],
            font=ui_font(11.5), wraplength=490, justify="left"
        )
        lbl_status.pack(anchor="w", padx=18, pady=(0, 8))

        btn_confirmar = criar_botao(
            janela, text="Criar Backup e Trocar Motor", variant="primary", height=42, font_size=13, state="disabled"
        )
        btn_confirmar.pack(fill="x", padx=18, pady=(0, 16))

        def set_status(msg, cor=None):
            if janela.winfo_exists():
                lbl_status.configure(text=msg, text_color=cor or THEME["text_secondary"])

        def atualizar_analise(_val=None):
            if not janela.winfo_exists():
                return
            motor_esc = combo_motor.get()
            ver_esc = combo_versao.get()
            for w in scroll_avisos.winfo_children():
                w.destroy()

            if not ver_esc or ver_esc in ("Carregando...", "Erro ao carregar"):
                lbl_aviso_titulo.configure(text="Carregando versões...", text_color=THEME["text_secondary"])
                btn_confirmar.configure(state="disabled")
                return

            nova_str = f"{motor_esc}-{ver_esc}"
            analise = avaliar_risco_troca_motor(
                versao_atual, nova_str, qtd_mods_manifesto=estado["qtd_mods"]
            )
            nivel = analise["nivel"]
            if nivel == "mesmo":
                card_aviso.configure(border_color=THEME["border_subtle"], fg_color=THEME["bg_card"])
                lbl_aviso_titulo.configure(text=analise["resumo"], text_color=THEME["text_muted"])
                btn_confirmar.configure(state="disabled")
            elif nivel == "seguro":
                card_aviso.configure(border_color=THEME["success"], fg_color=THEME["success_soft"])
                lbl_aviso_titulo.configure(text=analise["resumo"], text_color=THEME["success_text"])
                btn_confirmar.configure(state="normal" if not estado["ocupado"] else "disabled")
            elif nivel == "aviso":
                card_aviso.configure(border_color=THEME["warning"], fg_color=THEME["warning_soft"])
                lbl_aviso_titulo.configure(text=analise["resumo"], text_color=THEME["warning_text"])
                btn_confirmar.configure(state="normal" if not estado["ocupado"] else "disabled")
            else:  # perigo (downgrade)
                card_aviso.configure(border_color=THEME["danger"], fg_color=THEME["danger_soft"])
                lbl_aviso_titulo.configure(text=analise["resumo"], text_color=THEME["danger_text"])
                btn_confirmar.configure(state="normal" if not estado["ocupado"] else "disabled")

            # Ajusta cor do botão conforme risco
            if nivel == "perigo":
                btn_confirmar.configure(fg_color=THEME["danger"], hover_color=THEME["danger_hover"])
            elif nivel == "aviso":
                btn_confirmar.configure(fg_color=THEME["warning"], hover_color=THEME["warning_hover"])
            else:
                btn_confirmar.configure(fg_color=THEME["primary"], hover_color=THEME["primary_hover"])

            for texto in analise["avisos"]:
                ctk.CTkLabel(
                    scroll_avisos, text=f"• {texto}",
                    font=ui_font(12), text_color=THEME["text_primary"],
                    wraplength=455, justify="left", anchor="w"
                ).pack(fill="x", pady=4, padx=4)

        def carregar_versoes(motor_escolhido):
            estado["req_seq"] += 1
            req_id = estado["req_seq"]
            combo_versao.configure(values=["Carregando..."], state="disabled")
            combo_versao.set("Carregando...")
            atualizar_analise()

            def _worker():
                try:
                    versoes = listar_versoes(motor_escolhido)
                    erro = ""
                except Exception as e:
                    versoes = []
                    erro = str(e)

                def _aplicar():
                    if not janela.winfo_exists() or req_id != estado["req_seq"]:
                        return
                    if versoes:
                        combo_versao.configure(values=versoes, state="normal")
                        if mc_atual and mc_atual in versoes:
                            combo_versao.set(mc_atual)
                        else:
                            combo_versao.set(versoes[0])
                        atualizar_analise()
                    else:
                        combo_versao.configure(values=["Erro ao carregar"], state="disabled")
                        combo_versao.set("Erro ao carregar")
                        set_status(f"Erro ao buscar versões: {erro or 'sem resultados'}", THEME["danger_text"])
                        atualizar_analise()

                try:
                    janela.after(0, _aplicar)
                except Exception:
                    pass

            threading.Thread(target=_worker, daemon=True).start()

        def acao_executar_troca():
            if estado["ocupado"]:
                return
            if self.estado_cluster_atual in ("ONLINE", "INICIANDO") or self.is_running:
                set_status("O servidor precisa estar OFFLINE para trocar o motor.", THEME["danger_text"])
                return
            nova_str = f"{combo_motor.get()}-{combo_versao.get()}"
            estado["ocupado"] = True
            btn_confirmar.configure(state="disabled", text="Fazendo backup e aplicando troca...")
            combo_motor.configure(state="disabled")
            combo_versao.configure(state="disabled")
            set_status("Iniciando backup automático e migração segura...", THEME["warning_text"])

            def _worker():
                ok, msg = trocar_motor_servidor(
                    codigo,
                    nova_str,
                    callback_status=lambda m, c: janela.after(0, set_status, m, c) if janela.winfo_exists() else None,
                )
                if ok:
                    registrar_log_atividade(
                        DB_URL, codigo, self.logged_name,
                        f"trocou motor de {versao_atual} para {nova_str}"
                    )

                def _pos():
                    estado["ocupado"] = False
                    if ok:
                        self._atualizar_motor_no_dashboard(nova_str)
                        self.update_ui_status(f"Motor alterado para {nova_str}!", THEME["success_text"])
                    if janela.winfo_exists():
                        if ok:
                            set_status(msg, THEME["success_text"])
                            btn_confirmar.configure(text="Concluído!")
                            janela.after(1600, janela.destroy)
                        else:
                            set_status(msg, THEME["danger_text"])
                            combo_motor.configure(state="normal")
                            combo_versao.configure(state="normal")
                            btn_confirmar.configure(state="normal", text="Criar Backup e Trocar Motor")

                try:
                    self.after(0, _pos)
                except Exception:
                    pass

            threading.Thread(target=_worker, daemon=True).start()

        combo_motor.configure(command=carregar_versoes)
        combo_versao.configure(command=atualizar_analise)
        btn_confirmar.configure(command=acao_executar_troca)

        # Carrega contagem de mods no manifesto em segundo plano para enriquecer os avisos
        def _worker_manifesto():
            manif = obter_manifesto_conteudo(DB_URL, codigo)
            estado["qtd_mods"] = len(manif) if isinstance(manif, dict) else 0
            try:
                if janela.winfo_exists():
                    janela.after(0, atualizar_analise)
            except Exception:
                pass

        threading.Thread(target=_worker_manifesto, daemon=True).start()
        carregar_versoes(motor_inicial)

    # ==========================================
    # GERENCIADOR DE MUNDOS / TEMPORADAS (ADMIN / EDITOR)
    # ==========================================
    def abrir_gerenciador_mundos(self):
        codigo = self.servidor_atual
        if not codigo or self.cargo_atual not in ("admin", "editor"):
            return

        janela = ctk.CTkToplevel(self)
        estilizar_modal(janela, self, f"Mundos (Temporadas) — {self.nome_servidor_atual or codigo}", 560, 550, self._aplicar_icone_janela)

        estado = {"ocupado": False, "mundo_ativo": "", "mundos": {}}

        frame_topo = ctk.CTkFrame(janela, fg_color="transparent")
        frame_topo.pack(fill="x", padx=16, pady=(14, 6))
        ctk.CTkLabel(
            frame_topo, text="Mundos (Temporadas)",
            font=ui_font(17, "bold"), text_color=THEME["text_primary"]
        ).pack(side="left")
        btn_novo = criar_botao(frame_topo, text="+ Novo Mundo", variant="success", width=130, height=34, font_size=12)
        btn_novo.pack(side="right")

        lbl_status = ctk.CTkLabel(janela, text="Carregando mundos...", text_color=THEME["text_muted"], font=ui_font(12))
        lbl_status.pack(anchor="w", padx=16, pady=(0, 8))

        # Card do Mundo Ativo atual
        frame_ativo = criar_card(janela, corner_radius=12, fg_color=THEME["success_soft"], border_color=THEME["success"])
        frame_ativo.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkLabel(frame_ativo, text="MUNDO ATIVO ATUAL", font=ui_font(10, "bold"), text_color=THEME["success_text"]).pack(anchor="w", padx=14, pady=(10, 0))
        lbl_ativo_nome = ctk.CTkLabel(frame_ativo, text="Carregando...", font=ui_font(16, "bold"), text_color=THEME["text_primary"])
        lbl_ativo_nome.pack(anchor="w", padx=14, pady=(2, 2))
        lbl_ativo_meta = ctk.CTkLabel(frame_ativo, text="", font=ui_font(11.5), text_color=THEME["text_secondary"], justify="left")
        lbl_ativo_meta.pack(anchor="w", padx=14, pady=(0, 10))

        ctk.CTkLabel(janela, text="Mundos Salvos no Servidor", font=ui_font(13, "bold"), text_color=THEME["text_primary"]).pack(anchor="w", padx=16, pady=(0, 6))
        scroll_mundos = ctk.CTkScrollableFrame(
            janela, fg_color=THEME["bg_surface"], border_width=1, border_color=THEME["border_subtle"], corner_radius=12
        )
        scroll_mundos.pack(fill="both", expand=True, padx=16, pady=(0, 14))

        def set_status(msg, cor="gray"):
            if janela.winfo_exists():
                lbl_status.configure(text=msg, text_color=cor)

        def renderizar():
            if not janela.winfo_exists():
                return
            ativo_id = estado["mundo_ativo"]
            mundos = estado["mundos"]

            cfg_ativo = mundos.get(ativo_id, {})
            nome_at = cfg_ativo.get("nome", ativo_id or "Temporada 1")
            seed_at = cfg_ativo.get("seed") or "Aleatória"
            tipo_at = LEVEL_TYPE_PARA_LABEL.get(cfg_ativo.get("level_type", "default"), cfg_ativo.get("level_type", "default"))
            criado_at = cfg_ativo.get("criado_em") or "Legado"
            init_at = "Inicializado" if cfg_ativo.get("inicializado", True) else "Novo (será gerado ao iniciar)"

            lbl_ativo_nome.configure(text=nome_at)
            lbl_ativo_meta.configure(
                text=f"Criado em: {criado_at}  |  Seed: {seed_at}\nTipo: {tipo_at}  |  Estado: {init_at}"
            )

            for w in scroll_mundos.winfo_children():
                w.destroy()

            if not mundos:
                ctk.CTkLabel(scroll_mundos, text="Nenhum mundo encontrado.", text_color="gray").pack(pady=20)
                return

            server_online = (self.estado_cluster_atual in ("ONLINE", "INICIANDO") or self.is_running)
            ordenados = sorted(
                mundos.items(),
                key=lambda kv: (kv[0] != ativo_id, str(kv[1].get("criado_em", ""))),
            )
            for wid, cfg in ordenados:
                eh_ativo = (wid == ativo_id)
                card = ctk.CTkFrame(scroll_mundos, border_width=1 if eh_ativo else 0, border_color="#2e7d32")
                card.pack(fill="x", pady=4, padx=2)
                info = ctk.CTkFrame(card, fg_color="transparent")
                info.pack(side="left", fill="both", expand=True, padx=10, pady=8)

                titulo = f"{cfg.get('nome', wid)} (Ativo)" if eh_ativo else cfg.get("nome", wid)
                ctk.CTkLabel(info, text=titulo, font=ctk.CTkFont(size=13, weight="bold"), anchor="w").pack(anchor="w")
                seed_txt = cfg.get("seed") or "Aleatória"
                criado_txt = cfg.get("criado_em") or "Legado"
                sub = f"ID: {wid} | Criado: {criado_txt} | Seed: {seed_txt}"
                ctk.CTkLabel(info, text=sub, font=ctk.CTkFont(size=10), text_color="gray", anchor="w").pack(anchor="w")

                if not eh_ativo:
                    ctk.CTkButton(
                        card,
                        text="Ativar",
                        width=80,
                        height=30,
                        fg_color="#1f538d" if not server_online else "#52525b",
                        hover_color="#14375e",
                        command=lambda alvo_id=wid, alvo_nome=cfg.get("nome", wid): acao_ativar(alvo_id, alvo_nome),
                    ).pack(side="right", padx=10)

        def carregar_async():
            def _worker():
                ativo_id, mundos = obter_mundos_servidor(DB_URL, codigo)
                estado["mundo_ativo"] = ativo_id
                estado["mundos"] = mundos
                try:
                    if janela.winfo_exists():
                        janela.after(0, renderizar)
                        janela.after(0, lambda: set_status(f"{len(mundos)} mundo(s) encontrado(s).", THEME["text_muted"]))
                except Exception:
                    pass
            threading.Thread(target=_worker, daemon=True).start()

        def acao_ativar(world_id, world_nome):
            if estado["ocupado"]:
                return
            if self.estado_cluster_atual in ("ONLINE", "INICIANDO") or self.is_running:
                set_status("O servidor precisa estar OFFLINE para trocar de mundo.", "red")
                return

            estado["ocupado"] = True
            set_status(f"Ativando mundo '{world_nome}' e limpando cache local...", "orange")

            def _worker():
                ok, msg = ativar_mundo_servidor(DB_URL, codigo, world_id)
                if ok:
                    limpar_pastas_mundo_local(os.path.join(BASE_DIR, "ambiente_teste"))
                    registrar_log_atividade(DB_URL, codigo, self.logged_name, f"ativou o mundo '{world_nome}'")
                    estado["mundo_ativo"] = world_id
                estado["ocupado"] = False
                if janela.winfo_exists():
                    janela.after(0, renderizar)
                    janela.after(0, lambda: set_status(msg, "#2e7d32" if ok else "red"))

            threading.Thread(target=_worker, daemon=True).start()

        def abrir_modal_novo_mundo():
            modal = ctk.CTkToplevel(janela)
            self._aplicar_icone_janela(modal)
            modal.title("Criar Novo Mundo")
            modal.geometry("420x420")
            modal.attributes("-topmost", True)

            ctk.CTkLabel(modal, text="Novo Mundo (Temporada)", font=ctk.CTkFont(size=17, weight="bold")).pack(pady=(16, 10))

            entry_nome = ctk.CTkEntry(modal, placeholder_text="Nome do Mundo (ex: Temporada 2)")
            entry_nome.pack(pady=5, fill="x", padx=24)

            entry_seed = ctk.CTkEntry(modal, placeholder_text="Seed (deixe vazio para aleatória)")
            entry_seed.pack(pady=5, fill="x", padx=24)

            row_t = ctk.CTkFrame(modal, fg_color="transparent")
            row_t.pack(pady=6, fill="x", padx=24)
            ctk.CTkLabel(row_t, text="Tipo de Mundo:").pack(side="left")
            combo_t = ctk.CTkOptionMenu(row_t, values=[lbl for lbl, _ in TIPOS_MUNDO_UI], width=200)
            combo_t.set(TIPOS_MUNDO_UI[0][0])
            combo_t.pack(side="right")

            var_est = ctk.BooleanVar(value=True)
            ctk.CTkSwitch(modal, text="Gerar Estruturas", variable=var_est).pack(anchor="w", padx=24, pady=4)

            var_hc = ctk.BooleanVar(value=False)
            ctk.CTkSwitch(modal, text="Modo Hardcore", variable=var_hc).pack(anchor="w", padx=24, pady=4)

            var_ativar = ctk.BooleanVar(value=True)
            ctk.CTkSwitch(modal, text="Já definir como mundo ativo", variable=var_ativar).pack(anchor="w", padx=24, pady=6)

            lbl_m_status = ctk.CTkLabel(modal, text="", text_color="red", font=ctk.CTkFont(size=11), wraplength=360)
            lbl_m_status.pack(pady=(2, 4))

            btn_salvar_m = ctk.CTkButton(modal, text="Criar Mundo", fg_color="#2e7d32", hover_color="#1b5e20", height=38)
            btn_salvar_m.pack(pady=(4, 14), fill="x", padx=24)

            def salvar_novo():
                nome_m = entry_nome.get().strip()
                seed_m = entry_seed.get().strip()
                level_type_m = LABEL_PARA_LEVEL_TYPE.get(combo_t.get(), "default")
                est_m = var_est.get()
                hc_m = var_hc.get()
                ativar_m = var_ativar.get()

                if not nome_m:
                    lbl_m_status.configure(text="Informe o nome do mundo!", text_color="red")
                    return
                if ativar_m and (self.estado_cluster_atual in ("ONLINE", "INICIANDO") or self.is_running):
                    lbl_m_status.configure(text="Servidor está online. Desmarque 'Já definir como ativo' ou pare o servidor.", text_color="red")
                    return

                btn_salvar_m.configure(state="disabled", text="Criando...")
                lbl_m_status.configure(text="Salvando novo mundo no Firebase...", text_color="orange")

                def _worker():
                    ok, wid, msg = criar_mundo_servidor(
                        DB_URL, codigo, nome_m, seed_m, level_type_m, est_m, hc_m, definir_como_ativo=ativar_m
                    )
                    if ok:
                        if ativar_m:
                            limpar_pastas_mundo_local(os.path.join(BASE_DIR, "ambiente_teste"))
                        registrar_log_atividade(
                            DB_URL, codigo, self.logged_name,
                            f"criou o mundo '{nome_m}'" + (" (ativado)" if ativar_m else "")
                        )
                    def _pos():
                        if modal.winfo_exists():
                            if ok:
                                modal.destroy()
                            else:
                                btn_salvar_m.configure(state="normal", text="Criar Mundo")
                                lbl_m_status.configure(text=msg, text_color="red")
                        if ok and janela.winfo_exists():
                            set_status(msg, "#2e7d32")
                            carregar_async()
                    self.after(0, _pos)

                threading.Thread(target=_worker, daemon=True).start()

            btn_salvar_m.configure(command=salvar_novo)

        btn_novo.configure(command=abrir_modal_novo_mundo)
        carregar_async()

    # ==========================================
    # CONSOLE AO VIVO (HOST)
    # ==========================================
    def abrir_console_ao_vivo(self):
        if self._janela_console is not None and self._janela_console.winfo_exists():
            self._janela_console.lift()
            self._janela_console.focus_force()
            return

        janela = ctk.CTkToplevel(self)
        self._janela_console = janela
        estilizar_modal(janela, self, f"Console ao Vivo — {self.nome_servidor_atual or self.servidor_atual}", 760, 490, self._aplicar_icone_janela)

        frame_log = criar_card(janela, corner_radius=12, fg_color="#070A12", border_color=THEME["border_subtle"])
        frame_log.pack(fill="both", expand=True, padx=14, pady=(14, 10))

        scrollbar = tk.Scrollbar(frame_log)
        scrollbar.pack(side="right", fill="y", pady=6, padx=(0, 4))

        txt_console = tk.Text(
            frame_log,
            bg="#070A12",
            fg="#E2E8F0",
            insertbackground="#60A5FA",
            font=("Consolas", 10),
            wrap="word",
            bd=0,
            highlightthickness=0,
            state="disabled",
            yscrollcommand=scrollbar.set,
        )
        txt_console.pack(side="left", fill="both", expand=True, padx=10, pady=8)
        scrollbar.config(command=txt_console.yview)

        txt_console.tag_config("normal", foreground="#e4e4e7")
        txt_console.tag_config("warn", foreground="#f59e0b")
        txt_console.tag_config("error", foreground="#ef4444")
        txt_console.tag_config("cmd", foreground="#60a5fa")

        def _classificar_tag(linha):
            upper = linha.upper()
            if linha.startswith("> "):
                return "cmd"
            if "ERROR" in upper or "EXCEPTION" in upper or "FATAL" in upper:
                return "error"
            if "WARN" in upper:
                return "warn"
            return "normal"

        def _inserir_linha_ui(linha):
            if not janela.winfo_exists():
                return
            txt_console.configure(state="normal")
            txt_console.insert("end", linha + "\n", _classificar_tag(linha))
            # Mantém no máximo 500 linhas no widget para nunca travar a UI
            linhas_totais = int(txt_console.index("end-1c").split(".")[0])
            if linhas_totais > 500:
                txt_console.delete("1.0", f"{linhas_totais - 500}.0")
            txt_console.see("end")
            txt_console.configure(state="disabled")

        # Carrega histórico atual (até 500 linhas)
        for l in obter_historico_console():
            _inserir_linha_ui(l)

        def _on_nova_linha(linha):
            if janela.winfo_exists():
                janela.after(0, _inserir_linha_ui, linha)

        registrar_listener_console(_on_nova_linha)

        # Barra inferior de comando (stdin)
        frame_cmd = ctk.CTkFrame(janela, fg_color="transparent")
        frame_cmd.pack(fill="x", padx=12, pady=(0, 12))

        entry_cmd = ctk.CTkEntry(
            frame_cmd,
            placeholder_text="Digite um comando (ex: op Nick, whitelist add Nick, say Ola)...",
        )
        entry_cmd.pack(side="left", fill="x", expand=True, padx=(0, 8))

        def acao_enviar(_event=None):
            cmd = entry_cmd.get().strip()
            if not cmd:
                return
            entry_cmd.delete(0, "end")

            def _worker():
                ok, msg = enviar_comando_servidor(cmd)
                if not ok and janela.winfo_exists():
                    janela.after(0, _inserir_linha_ui, f"[ERROR] {msg}")

            threading.Thread(target=_worker, daemon=True).start()

        btn_enviar = ctk.CTkButton(
            frame_cmd, text="Enviar", width=96, fg_color="#1f538d", hover_color="#14375e", command=acao_enviar
        )
        btn_enviar.pack(side="right")
        entry_cmd.bind("<Return>", acao_enviar)

        def _ao_fechar():
            remover_listener_console(_on_nova_linha)
            self._janela_console = None
            janela.destroy()

        janela.protocol("WM_DELETE_WINDOW", _ao_fechar)

    # ==========================================
    # BACKUPS ROTATIVOS DO MUNDO (ADMIN / EDITOR)
    # ==========================================
    def abrir_gerenciador_backups(self):
        codigo = self.servidor_atual
        if not codigo:
            return

        janela = ctk.CTkToplevel(self)
        estilizar_modal(janela, self, f"Backups do Mundo — {codigo}", 550, 490, self._aplicar_icone_janela)

        estado = {"ocupado": False}

        frame_topo = ctk.CTkFrame(janela, fg_color="transparent")
        frame_topo.pack(fill="x", padx=16, pady=(14, 6))
        ctk.CTkLabel(
            frame_topo, text="Backups Rotativos (Máx. 5)",
            font=ui_font(16, "bold"), text_color=THEME["text_primary"]
        ).pack(side="left")

        btn_criar = criar_botao(frame_topo, text="Criar Backup Agora", variant="success", width=155, height=34, font_size=12)
        btn_criar.pack(side="right")

        lbl_status = ctk.CTkLabel(janela, text="Carregando backups do Google Drive...", text_color=THEME["text_muted"], font=ui_font(12))
        lbl_status.pack(anchor="w", padx=16, pady=(0, 8))

        scroll_backups = ctk.CTkScrollableFrame(
            janela, fg_color=THEME["bg_surface"], border_width=1, border_color=THEME["border_subtle"], corner_radius=12
        )
        scroll_backups.pack(fill="both", expand=True, padx=16, pady=(0, 14))

        def set_status(msg, cor="gray"):
            if janela.winfo_exists():
                lbl_status.configure(text=msg, text_color=cor)

        def carregar_lista():
            def _worker():
                ok, lista, err = listar_backups_servidor(codigo)
                if janela.winfo_exists():
                    if ok:
                        janela.after(0, lambda: renderizar(lista))
                        janela.after(0, lambda: set_status(f"{len(lista)} backup(s) disponível(is).", "gray"))
                    else:
                        janela.after(0, lambda: set_status(err, "red"))

            threading.Thread(target=_worker, daemon=True).start()

        def confirmar_restaurar(item):
            if self.estado_cluster_atual == "ONLINE" or self.is_running:
                set_status("O servidor precisa estar OFFLINE para restaurar um backup.", THEME["danger_text"])
                return

            motor_bkp = item.get("versao_motor") or ""
            detalhe_motor = (
                f"\nMotor salvo neste backup: {motor_bkp}\n(O motor e a lista de mods também serão restaurados.)"
                if motor_bkp
                else "\n(Backup legado: apenas o mapa world/ será restaurado.)"
            )

            modal = ctk.CTkToplevel(janela)
            estilizar_modal(modal, janela, "Confirmar Restauração", 420, 240, self._aplicar_icone_janela)

            ctk.CTkLabel(modal, text="Restaurar Backup?", font=ui_font(17, "bold"), text_color=THEME["warning_text"]).pack(pady=(18, 8))
            ctk.CTkLabel(
                modal,
                text=f"Backup: {item['label']}{detalhe_motor}\n\nO mundo atual será substituído e sincronizado no Drive.",
                justify="center",
                font=ui_font(12),
                text_color=THEME["text_secondary"],
                wraplength=370,
            ).pack(pady=(0, 16), padx=18)

            row = ctk.CTkFrame(modal, fg_color="transparent")
            row.pack(fill="x", padx=22)
            criar_botao(row, text="Cancelar", variant="secondary", height=36, font_size=12, command=modal.destroy).pack(side="left", expand=True, fill="x", padx=(0, 6))
            criar_botao(
                row, text="Confirmar Restauração", variant="warning", height=36, font_size=12,
                command=lambda: executar_restauracao(item, modal),
            ).pack(side="right", expand=True, fill="x", padx=(6, 0))

        def executar_restauracao(item, modal):
            modal.destroy()
            if estado["ocupado"]:
                return
            estado["ocupado"] = True
            btn_criar.configure(state="disabled")
            set_status(f"Restaurando backup {item['label']}...", THEME["warning_text"])

            def _worker():
                ok, msg, meta = restaurar_backup_servidor(
                    codigo,
                    item["filename"],
                    callback_status=lambda m, c: janela.after(0, set_status, m, c) if janela.winfo_exists() else None,
                )
                if ok:
                    motor_rest = (meta or {}).get("versao_motor") or ""
                    sufixo = f" + motor {motor_rest}" if motor_rest else ""
                    registrar_log_atividade(DB_URL, codigo, self.logged_name, f"restaurou backup ({item['label']}{sufixo})")
                    if motor_rest:
                        self.after(0, lambda v=motor_rest: self._atualizar_motor_no_dashboard(v))
                estado["ocupado"] = False
                if janela.winfo_exists():
                    janela.after(0, lambda: btn_criar.configure(state="normal"))
                    janela.after(0, lambda: set_status(msg, THEME["success_text"] if ok else THEME["danger_text"]))

            threading.Thread(target=_worker, daemon=True).start()

        def acao_criar_backup():
            if estado["ocupado"]:
                return
            estado["ocupado"] = True
            btn_criar.configure(state="disabled", text="Criando...")
            set_status("Compactando mundo e configuração do motor...", THEME["warning_text"])

            def _worker():
                ok, msg = criar_backup_servidor(
                    codigo,
                    callback_status=lambda m, c: janela.after(0, set_status, m, c) if janela.winfo_exists() else None,
                )
                if ok:
                    registrar_log_atividade(DB_URL, codigo, self.logged_name, f"criou backup do mundo ({self.versao_atual})")
                estado["ocupado"] = False
                if janela.winfo_exists():
                    janela.after(0, lambda: btn_criar.configure(state="normal", text="Criar Backup Agora"))
                    janela.after(0, lambda: set_status(msg, THEME["success_text"] if ok else THEME["danger_text"]))
                    if ok:
                        carregar_lista()

            threading.Thread(target=_worker, daemon=True).start()

        def renderizar(lista):
            if not janela.winfo_exists():
                return
            for w in scroll_backups.winfo_children():
                w.destroy()

            if not lista:
                ctk.CTkLabel(scroll_backups, text="Nenhum backup criado ainda.", text_color=THEME["text_muted"], font=ui_font(12)).pack(pady=24)
                return

            server_online = (self.estado_cluster_atual == "ONLINE" or self.is_running)
            for item in lista:
                card = criar_card(scroll_backups, corner_radius=10, fg_color=THEME["bg_card"])
                card.pack(fill="x", pady=4, padx=2)
                info = ctk.CTkFrame(card, fg_color="transparent")
                info.pack(side="left", fill="both", expand=True, padx=12, pady=8)

                motor_tag = f"  ·  {item['versao_motor']}" if item.get("versao_motor") else ""
                ctk.CTkLabel(
                    info, text=f"{item['label']}{motor_tag}",
                    font=ui_font(13, "bold"), text_color=THEME["text_primary"], anchor="w"
                ).pack(anchor="w")
                sub_parts = [item["filename"]]
                if item.get("motivo"):
                    sub_parts.append(item["motivo"])
                ctk.CTkLabel(
                    info, text="  —  ".join(sub_parts),
                    font=ui_font(10.5), text_color=THEME["text_muted"], anchor="w", wraplength=320, justify="left"
                ).pack(anchor="w")
                criar_botao(
                    card,
                    text="Restaurar",
                    variant="warning" if not server_online else "secondary",
                    width=92,
                    height=30,
                    font_size=12,
                    state="disabled" if server_online else "normal",
                    command=lambda it=item: confirmar_restaurar(it),
                ).pack(side="right", padx=12)

        btn_criar.configure(command=acao_criar_backup)
        carregar_lista()

    # ==========================================
    # HISTÓRICO DE ATIVIDADES (SOMENTE LEITURA)
    # ==========================================
    def abrir_historico_atividades(self):
        codigo = self.servidor_atual
        if not codigo:
            return

        janela = ctk.CTkToplevel(self)
        estilizar_modal(janela, self, f"Histórico de Atividades — {codigo}", 520, 480, self._aplicar_icone_janela)

        ctk.CTkLabel(
            janela, text="Histórico de Atividades (Últimos 30)",
            font=ui_font(16, "bold"), text_color=THEME["text_primary"]
        ).pack(pady=(16, 8), padx=16, anchor="w")
        scroll_logs = ctk.CTkScrollableFrame(
            janela, fg_color=THEME["bg_surface"], border_width=1, border_color=THEME["border_subtle"], corner_radius=12
        )
        scroll_logs.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        ctk.CTkLabel(scroll_logs, text="Carregando histórico...", text_color=THEME["text_muted"], font=ui_font(12)).pack(pady=20)

        def _renderizar(logs):
            if not janela.winfo_exists():
                return
            for w in scroll_logs.winfo_children():
                w.destroy()
            if not logs:
                ctk.CTkLabel(scroll_logs, text="Nenhuma atividade registrada ainda.", text_color="gray").pack(pady=20)
                return
            for entry in logs:
                ts = entry.get("timestamp", 0)
                data_str = datetime.fromtimestamp(ts).strftime("%d/%m %H:%M") if ts else "--/-- --:--"
                usuario = entry.get("usuario", "sistema")
                acao = entry.get("acao", "")
                row = ctk.CTkFrame(scroll_logs)
                row.pack(fill="x", pady=3, padx=2)
                ctk.CTkLabel(
                    row,
                    text=f"[{data_str}] {usuario} — {acao}",
                    font=ctk.CTkFont(size=12),
                    anchor="w",
                    wraplength=420,
                    justify="left",
                ).pack(fill="x", padx=10, pady=6)

        def _worker():
            _, logs = obter_logs_atividade(DB_URL, codigo)
            if janela.winfo_exists():
                janela.after(0, _renderizar, logs)

        threading.Thread(target=_worker, daemon=True).start()

    # ==========================================
    # GERENCIADOR DE CONTEÚDO (MODRINTH - ADMIN/EDITOR)
    # ==========================================
    def abrir_gerenciador_conteudo(self):
        codigo = self.servidor_atual
        if not codigo:
            return

        mc_ver_detectada, loader_detectado = parse_motor_info(self.versao_atual)
        loader_travado = loader_detectado or "vanilla"
        tipos_disponiveis = tipos_permitidos_para_motor(loader_travado)
        nome_motor_exibicao = loader_travado.capitalize()

        janela = ctk.CTkToplevel(self)
        estilizar_modal(
            janela, self,
            f"Gerenciar Conteúdo — {codigo} ({nome_motor_exibicao} {mc_ver_detectada or ''})",
            800, 650, self._aplicar_icone_janela
        )

        estado_modal = {
            "manifesto": {},
            "ocupado": False,
            "resultados": [],
            "pagina": 1,
            "total_paginas": 1,
            "total_hits": 0,
            "query_atual": "",
            "tipo_atual": tipos_disponiveis[0],
            "buscando": False,
        }
        PAGE_SIZE = 20

        # Cabeçalho + Exportar .mrpack
        frame_topo = ctk.CTkFrame(janela, fg_color="transparent")
        frame_topo.pack(fill="x", padx=16, pady=(14, 8))
        ctk.CTkLabel(
            frame_topo, text="Gerenciar Conteúdo (Modrinth)",
            font=ui_font(18, "bold"), text_color=THEME["text_primary"]
        ).pack(side="left")
        btn_exportar_mrpack = criar_botao(
            frame_topo, text="Exportar .mrpack", variant="secondary", width=136, height=30, font_size=12
        )
        btn_exportar_mrpack.pack(side="right")

        # Barra de contexto travada no Motor e Versão do servidor
        frame_filtros = criar_card(janela, corner_radius=10, fg_color=THEME["bg_surface"])
        frame_filtros.pack(fill="x", padx=16, pady=(0, 8))

        ctk.CTkLabel(
            frame_filtros,
            text=f"Motor: {nome_motor_exibicao}   ·   Versão MC: {mc_ver_detectada or 'Todas'}",
            font=ui_font(12, "bold"), text_color=THEME["primary_text"]
        ).pack(side="left", padx=(14, 16), pady=9)

        ctk.CTkLabel(frame_filtros, text="Tipo:", font=ui_font(12), text_color=THEME["text_secondary"]).pack(side="left", padx=(0, 6), pady=9)
        combo_tipo = criar_option_menu(frame_filtros, values=tipos_disponiveis, width=130, height=30)
        combo_tipo.set(tipos_disponiveis[0])
        combo_tipo.pack(side="left", padx=(0, 10), pady=9)

        if loader_travado == "vanilla":
            ctk.CTkLabel(
                frame_filtros,
                text="(Servidores Vanilla suportam apenas Texturas)",
                font=ui_font(11),
                text_color=THEME["text_muted"],
            ).pack(side="right", padx=12)

        # Barra de busca
        frame_busca = ctk.CTkFrame(janela, fg_color="transparent")
        frame_busca.pack(fill="x", padx=16, pady=(0, 6))
        placeholder_busca = (
            "Buscar texturas no Modrinth (deixe vazio para ver as mais populares)..."
            if loader_travado == "vanilla"
            else (
                "Buscar plugins Paper no Modrinth (deixe vazio para ver os mais populares)..."
                if loader_travado in ("paper", "spigot", "purpur", "bukkit", "folia")
                else "Buscar mods/modpacks Fabric no Modrinth (deixe vazio para ver os mais populares)..."
            )
        )
        entry_busca = criar_input(frame_busca, placeholder_text=placeholder_busca, height=38)
        entry_busca.pack(side="left", fill="x", expand=True, padx=(0, 8))
        btn_buscar = criar_botao(frame_busca, text="Buscar", variant="primary", width=104, height=38, font_size=12.5)
        btn_buscar.pack(side="right")

        lbl_mod_status = ctk.CTkLabel(
            janela, text="Carregando manifesto e catálogo do Modrinth...",
            text_color=THEME["text_muted"], font=ui_font(12)
        )
        lbl_mod_status.pack(anchor="w", padx=18, pady=(0, 6))

        # Corpo em duas colunas: Resultados da Busca | Instalados no Servidor
        frame_corpo = ctk.CTkFrame(janela, fg_color="transparent")
        frame_corpo.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        frame_corpo.grid_columnconfigure(0, weight=1)
        frame_corpo.grid_columnconfigure(1, weight=1)
        frame_corpo.grid_rowconfigure(1, weight=1)

        lbl_resultados_titulo = ctk.CTkLabel(frame_corpo, text="Resultados da Busca (0)", font=ui_font(13, "bold"), text_color=THEME["text_primary"])
        lbl_resultados_titulo.grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 6))
        lbl_instalados_titulo = ctk.CTkLabel(frame_corpo, text="Instalados no Servidor (0)", font=ui_font(13, "bold"), text_color=THEME["text_primary"])
        lbl_instalados_titulo.grid(row=0, column=1, sticky="w", padx=(8, 0), pady=(0, 6))

        scroll_resultados = ctk.CTkScrollableFrame(
            frame_corpo, fg_color=THEME["bg_surface"], border_width=1, border_color=THEME["border_subtle"], corner_radius=12
        )
        scroll_resultados.grid(row=1, column=0, sticky="nsew", padx=(0, 8))

        scroll_instalados = ctk.CTkScrollableFrame(
            frame_corpo, fg_color=THEME["bg_surface"], border_width=1, border_color=THEME["border_subtle"], corner_radius=12
        )
        scroll_instalados.grid(row=1, column=1, rowspan=2, sticky="nsew", padx=(8, 0))

        # Barra de paginação limpa abaixo dos resultados
        frame_paginacao = ctk.CTkFrame(frame_corpo, fg_color="transparent")
        frame_paginacao.grid(row=2, column=0, sticky="ew", padx=(0, 8), pady=(8, 0))
        btn_pag_ant = criar_botao(
            frame_paginacao, text="Anterior", variant="secondary", width=86, height=30, font_size=12, state="disabled"
        )
        btn_pag_ant.pack(side="left")
        lbl_paginacao = ctk.CTkLabel(
            frame_paginacao, text="Página 1 de 1", font=ui_font(11.5), text_color=THEME["text_secondary"]
        )
        lbl_paginacao.pack(side="left", expand=True)
        btn_pag_prox = criar_botao(
            frame_paginacao, text="Próxima", variant="secondary", width=86, height=30, font_size=12, state="disabled"
        )
        btn_pag_prox.pack(side="right")

        def set_status(msg, cor="gray"):
            if janela.winfo_exists():
                lbl_mod_status.configure(text=msg, text_color=cor)

        def renderizar_instalados():
            if not janela.winfo_exists():
                return
            for w in scroll_instalados.winfo_children():
                w.destroy()

            manifesto = estado_modal["manifesto"]
            lbl_instalados_titulo.configure(text=f"Instalados no Servidor ({len(manifesto)})")
            if not manifesto:
                ctk.CTkLabel(scroll_instalados, text="Nenhum item adicionado ainda.", text_color="gray").pack(pady=20)
                return

            itens_ordenados = sorted(manifesto.items(), key=lambda kv: str(kv[1].get("nome", kv[0])).lower())
            for item_id, item in itens_ordenados:
                card = ctk.CTkFrame(scroll_instalados)
                card.pack(fill="x", pady=4, padx=2)
                info = ctk.CTkFrame(card, fg_color="transparent")
                info.pack(side="left", fill="both", expand=True, padx=8, pady=6)
                ctk.CTkLabel(info, text=item.get("nome", item_id), font=ctk.CTkFont(size=12, weight="bold"), anchor="w", wraplength=215, justify="left").pack(anchor="w")
                sub = f"{item.get('tipo', 'mod')} | Client: {item.get('client_side', '?')} | Server: {item.get('server_side', '?')}"
                ctk.CTkLabel(info, text=sub, font=ctk.CTkFont(size=10), text_color="gray", anchor="w").pack(anchor="w")
                ctk.CTkButton(
                    card, text="Remover", width=72, height=28,
                    fg_color="#8b0000", hover_color="#5e0000",
                    command=lambda iid=item_id: acao_remover(iid),
                ).pack(side="right", padx=8)

        def carregar_manifesto_async():
            def _worker():
                manifesto = obter_manifesto_conteudo(DB_URL, codigo)
                estado_modal["manifesto"] = manifesto
                if janela.winfo_exists():
                    janela.after(0, renderizar_instalados)
                    janela.after(0, lambda: renderizar_resultados(reset=True))
            threading.Thread(target=_worker, daemon=True).start()

        def acao_remover(item_id):
            if estado_modal["ocupado"]:
                return
            estado_modal["ocupado"] = True
            set_status(f"Removendo '{item_id}' do manifesto...", "orange")

            def _worker():
                nome_removido = estado_modal["manifesto"].get(item_id, {}).get("nome", item_id)
                ok, msg = remover_item_manifesto(DB_URL, codigo, item_id)
                if ok:
                    estado_modal["manifesto"].pop(item_id, None)
                    registrar_log_atividade(DB_URL, codigo, self.logged_name, f"removeu {nome_removido}")
                estado_modal["ocupado"] = False
                if janela.winfo_exists():
                    janela.after(0, renderizar_instalados)
                    janela.after(0, lambda: renderizar_resultados(reset=True))
                    janela.after(0, lambda: set_status(msg, "#2e7d32" if ok else "red"))

            threading.Thread(target=_worker, daemon=True).start()

        def acao_adicionar(item_busca):
            if estado_modal["ocupado"]:
                return
            estado_modal["ocupado"] = True
            pid = item_busca["project_id"]
            nome = item_busca["nome"]
            tipo_sel = combo_tipo.get()

            set_status(f"Resolvendo '{nome}' e dependências no Modrinth...", "orange")

            def _worker():
                if tipo_sel == "Modpacks" or item_busca.get("tipo") == "modpack":
                    ok, novos_itens, err = extrair_modpack_mrpack(pid, mc_ver_detectada, loader_travado)
                else:
                    instalados_ids = set(estado_modal["manifesto"].keys())
                    ok, novos_itens, err = resolver_dependencias_recursivo(
                        project_id=pid,
                        mc_version=mc_ver_detectada,
                        loader=loader_travado,
                        tipo=tipo_sel,
                        instalados_ids=instalados_ids,
                    )

                if not ok:
                    estado_modal["ocupado"] = False
                    if janela.winfo_exists():
                        janela.after(0, lambda: set_status(err, "red"))
                    return

                if not novos_itens:
                    estado_modal["ocupado"] = False
                    if janela.winfo_exists():
                        janela.after(0, lambda: set_status(f"'{nome}' já está no manifesto.", "gray"))
                    return

                ok_save, msg_save = salvar_itens_manifesto(DB_URL, codigo, novos_itens)
                if ok_save:
                    for it in novos_itens:
                        estado_modal["manifesto"][it["project_id"]] = it
                    registrar_log_atividade(DB_URL, codigo, self.logged_name, f"adicionou {nome}")
                estado_modal["ocupado"] = False

                if janela.winfo_exists():
                    janela.after(0, renderizar_instalados)
                    janela.after(0, lambda: renderizar_resultados(reset=True))
                    janela.after(0, lambda: set_status(
                        f"Adicionado '{nome}': {msg_save}" if ok_save else msg_save,
                        "#2e7d32" if ok_save else "red",
                    ))

            threading.Thread(target=_worker, daemon=True).start()

        def renderizar_resultados(reset=True):
            if not janela.winfo_exists():
                return
            for w in scroll_resultados.winfo_children():
                w.destroy()

            resultados = estado_modal["resultados"]
            total_hits = estado_modal["total_hits"]
            pagina = estado_modal["pagina"]
            total_paginas = estado_modal["total_paginas"]

            lbl_resultados_titulo.configure(
                text=f"Resultados ({total_hits} encontrados)" if total_hits else "Resultados da Busca (0)"
            )
            lbl_paginacao.configure(text=f"Página {pagina} de {total_paginas}")
            btn_pag_ant.configure(state="normal" if (pagina > 1 and not estado_modal["buscando"]) else "disabled")
            btn_pag_prox.configure(state="normal" if (pagina < total_paginas and not estado_modal["buscando"]) else "disabled")

            if not resultados:
                ctk.CTkLabel(scroll_resultados, text="Nenhum resultado encontrado.", text_color="gray").pack(pady=20)
                return

            instalados = estado_modal["manifesto"]
            for item in resultados:
                card = ctk.CTkFrame(scroll_resultados)
                card.pack(fill="x", pady=4, padx=2)
                info = ctk.CTkFrame(card, fg_color="transparent")
                info.pack(side="left", fill="both", expand=True, padx=8, pady=6)
                ctk.CTkLabel(info, text=item["nome"], font=ctk.CTkFont(size=12, weight="bold"), anchor="w", wraplength=215, justify="left").pack(anchor="w")
                desc = (item.get("descricao") or "")[:90]
                ctk.CTkLabel(info, text=desc, font=ctk.CTkFont(size=10), text_color="gray", anchor="w", wraplength=215, justify="left").pack(anchor="w")

                ja_existe = item["project_id"] in instalados
                ctk.CTkButton(
                    card,
                    text="Instalado" if ja_existe else "Adicionar",
                    width=78,
                    height=28,
                    fg_color="#52525b" if ja_existe else "#2e7d32",
                    hover_color="#52525b" if ja_existe else "#1b5e20",
                    state="disabled" if ja_existe else "normal",
                    command=lambda it=item: acao_adicionar(it),
                ).pack(side="right", padx=8)

            # Volta o scroll para o topo ao trocar de página
            if reset:
                try:
                    scroll_resultados._parent_canvas.yview_moveto(0)
                except Exception:
                    pass

        def acao_buscar(_event=None, pagina=1):
            if estado_modal["buscando"]:
                return
            estado_modal["buscando"] = True

            pagina_alvo = max(1, int(pagina))
            if pagina_alvo == 1 and _event is not None or pagina == 1:
                query = entry_busca.get().strip()
                tipo_sel = combo_tipo.get()
                estado_modal["query_atual"] = query
                estado_modal["tipo_atual"] = tipo_sel
            else:
                query = estado_modal["query_atual"]
                tipo_sel = estado_modal["tipo_atual"]

            offset = (pagina_alvo - 1) * PAGE_SIZE
            btn_buscar.configure(state="disabled", text="Buscando...")
            btn_pag_ant.configure(state="disabled")
            btn_pag_prox.configure(state="disabled")
            set_status(
                f"Buscando {tipo_sel} ({nome_motor_exibicao} {mc_ver_detectada or 'todas'}) — página {pagina_alvo}...",
                "orange",
            )

            def _worker():
                ok, novos, total_hits, err = buscar_modrinth_paginado(
                    query=query,
                    tipo=tipo_sel,
                    mc_version=mc_ver_detectada,
                    loader=loader_travado,
                    limit=PAGE_SIZE,
                    offset=offset,
                )
                estado_modal["buscando"] = False
                if janela.winfo_exists():
                    janela.after(0, lambda: btn_buscar.configure(state="normal", text="Buscar"))
                    if ok:
                        total_paginas = max(1, math.ceil(total_hits / PAGE_SIZE)) if total_hits else 1
                        estado_modal["resultados"] = list(novos)
                        estado_modal["pagina"] = min(pagina_alvo, total_paginas)
                        estado_modal["total_paginas"] = total_paginas
                        estado_modal["total_hits"] = total_hits
                        janela.after(0, lambda: renderizar_resultados(reset=True))
                        janela.after(0, lambda: set_status(
                            f"Página {estado_modal['pagina']} de {total_paginas} ({total_hits} {tipo_sel.lower()} compatíveis).",
                            "gray",
                        ))
                    else:
                        janela.after(0, lambda: renderizar_resultados(reset=False))
                        janela.after(0, lambda: set_status(err, "red"))

            threading.Thread(target=_worker, daemon=True).start()

        def acao_exportar_mrpack():
            manifesto = estado_modal["manifesto"]
            if not manifesto:
                set_status("Adicione itens ao manifesto antes de exportar .mrpack.", "red")
                return
            nome_padrao = f"{(self.nome_servidor_atual or codigo).replace(' ', '_')}.mrpack"
            destino = filedialog.asksaveasfilename(
                parent=janela,
                title="Exportar Modpack (.mrpack)",
                initialfile=nome_padrao,
                defaultextension=".mrpack",
                filetypes=[("Modrinth Modpack", "*.mrpack"), ("Todos os arquivos", "*.*")],
            )
            if not destino:
                return

            set_status("Gerando arquivo .mrpack...", "orange")

            def _worker():
                ok, msg = exportar_manifesto_para_mrpack(
                    manifesto=dict(manifesto),
                    destino_mrpack=destino,
                    nome_pack=self.nome_servidor_atual or codigo,
                    mc_version=mc_ver_detectada,
                    loader=loader_travado,
                )
                if janela.winfo_exists():
                    janela.after(0, lambda: set_status(msg, "#2e7d32" if ok else "red"))

            threading.Thread(target=_worker, daemon=True).start()

        btn_pag_ant.configure(command=lambda: acao_buscar(pagina=estado_modal["pagina"] - 1))
        btn_pag_prox.configure(command=lambda: acao_buscar(pagina=estado_modal["pagina"] + 1))
        combo_tipo.configure(command=lambda _v: acao_buscar(pagina=1))
        btn_exportar_mrpack.configure(command=acao_exportar_mrpack)
        btn_buscar.configure(command=lambda: acao_buscar(pagina=1))
        entry_busca.bind("<Return>", lambda _e: acao_buscar(pagina=1))
        carregar_manifesto_async()
        # Carrega automaticamente a página 1 dos itens mais populares ao abrir
        acao_buscar(pagina=1)

    def abrir_modal_tailscale(self):
        janela_ts = ctk.CTkToplevel(self)
        estilizar_modal(janela_ts, self, "Tailscale Auth Key", 380, 240, self._aplicar_icone_janela)

        ctk.CTkLabel(janela_ts, text="Trocar Auth Key", font=ui_font(18, "bold"), text_color=THEME["text_primary"]).pack(pady=(20, 4))
        ctk.CTkLabel(janela_ts, text="Cole a nova chave do Tailscale abaixo:", text_color=THEME["text_secondary"], font=ui_font(12)).pack(pady=(0, 12))

        entry_ts = criar_input(janela_ts, placeholder_text="tskey-auth-...", height=38)
        entry_ts.pack(pady=4, fill="x", padx=28)

        lbl_status = ctk.CTkLabel(janela_ts, text="", text_color=THEME["danger_text"], font=ui_font(12))
        lbl_status.pack(pady=(4, 4))

        def salvar():
            nova_key = entry_ts.get().strip()
            if not nova_key:
                lbl_status.configure(text="Insira a nova chave!", text_color=THEME["danger_text"])
                return

            sucesso, msg = atualizar_tailscale_key(DB_URL, self.servidor_atual, nova_key)
            if sucesso:
                lbl_status.configure(text=msg, text_color=THEME["success_text"])
                janela_ts.after(1500, janela_ts.destroy)
            else:
                lbl_status.configure(text=msg, text_color=THEME["danger_text"])

        criar_botao(janela_ts, text="Salvar Nova Chave", variant="success", height=38, command=salvar).pack(pady=(4, 14), fill="x", padx=28)


    def do_register(self):
        nome = self.reg_nome.get().strip()
        email = self.reg_email.get().strip().lower()
        senha = self.reg_senha.get()
        senha_conf = self.reg_senha_conf.get()
        if not nome or not email or not senha:
            self.lbl_reg_status.configure(text="Preencha nome, e-mail e senha!", text_color="red")
            return
        if senha != senha_conf:
            self.lbl_reg_status.configure(text="As senhas não coincidem!", text_color="red")
            return

        self.btn_reg_submit.configure(state="disabled", text="Cadastrando...")
        self.lbl_reg_status.configure(text="Criando conta no Firebase Auth...", text_color="orange")

        def _worker():
            sucesso, retorno = cadastrar_usuario(DB_URL, email, senha, nome)
            def _pos():
                self.btn_reg_submit.configure(state="normal", text="Finalizar Cadastro")
                if sucesso and isinstance(retorno, dict):
                    self.lbl_reg_status.configure(text="Cadastro concluído!", text_color="#2e7d32")
                    self.save_session(
                        uid=retorno["uid"],
                        nome=retorno["nome"],
                        email=retorno["email"],
                        refresh_token=retorno.get("refresh_token", ""),
                    )
                    self.lbl_hub_welcome.configure(text=f"Bem-vindo(a), {retorno['nome']}")
                    self.after(600, self.carregar_hub)
                else:
                    self.lbl_reg_status.configure(text=str(retorno), text_color="red")
            self.after(0, _pos)

        threading.Thread(target=_worker, daemon=True).start()

    def do_login(self):
        email = self.log_email.get().strip().lower()
        senha = self.log_senha.get()
        if not email or not senha:
            self.lbl_log_status.configure(text="Preencha o e-mail e a senha!", text_color="red")
            return

        self.btn_log_submit.configure(state="disabled", text="Entrando...")
        self.lbl_log_status.configure(text="Autenticando...", text_color="orange")

        def _worker():
            sucesso, retorno = fazer_login(DB_URL, email, senha)
            def _pos():
                self.btn_log_submit.configure(state="normal", text="Entrar")
                if sucesso and isinstance(retorno, dict):
                    self.lbl_log_status.configure(text="Login efetuado com sucesso!", text_color="#2e7d32")
                    self.save_session(
                        uid=retorno["uid"],
                        nome=retorno["nome"],
                        email=retorno["email"],
                        refresh_token=retorno.get("refresh_token", ""),
                    )
                    self.lbl_hub_welcome.configure(text=f"Bem-vindo(a), {retorno['nome']}")
                    self.after(600, self.carregar_hub)
                else:
                    self.lbl_log_status.configure(text=str(retorno), text_color="red")
            self.after(0, _pos)

        threading.Thread(target=_worker, daemon=True).start()

    def acao_esqueci_senha(self):
        email = self.log_email.get().strip().lower()
        if not email:
            self.lbl_log_status.configure(
                text="Digite seu e-mail acima e clique novamente em 'Esqueci minha senha'.",
                text_color="orange",
            )
            return

        self.btn_esqueci_senha.configure(state="disabled")
        self.lbl_log_status.configure(text="Enviando e-mail de recuperação...", text_color="orange")

        def _worker():
            ok, msg = recuperar_senha(email)
            def _pos():
                self.btn_esqueci_senha.configure(state="normal")
                self.lbl_log_status.configure(text=msg, text_color="#2e7d32" if ok else "red")
            self.after(0, _pos)

        threading.Thread(target=_worker, daemon=True).start()

    def acao_login_google(self, origem="login"):
        lbl = self.lbl_log_status if origem == "login" else self.lbl_reg_status
        botoes = [self.btn_log_google, self.btn_reg_google]
        for b in botoes:
            b.configure(state="disabled", text="Aguardando navegador...")
        lbl.configure(text="Conclua o login com Google na aba aberta no navegador...", text_color="orange")

        def _worker():
            sucesso, retorno = fazer_login_google(DB_URL)

            def _pos():
                for b in botoes:
                    b.configure(state="normal", text="Continuar com Google")
                if sucesso and isinstance(retorno, dict):
                    lbl.configure(text="Login com Google concluído!", text_color="#2e7d32")
                    self.save_session(
                        uid=retorno["uid"],
                        nome=retorno["nome"],
                        email=retorno["email"],
                        refresh_token=retorno.get("refresh_token", ""),
                    )
                    self.lbl_hub_welcome.configure(text=f"Bem-vindo(a), {retorno['nome']}")
                    self.after(500, self.carregar_hub)
                else:
                    lbl.configure(text=str(retorno), text_color="red")

            self.after(0, _pos)

        threading.Thread(target=_worker, daemon=True).start()

    # ==========================================
    # GERADOR DE TOKEN AUTOMÁTICO
    # ==========================================
    def acao_gerar_rclone_token(self):
        """Inicia o processo invisível do Rclone e aguarda o navegador"""
        self.btn_gerar_rclone.configure(state="disabled", text="⏳ Aguardando Autorização no Navegador...")
        self.lbl_create_status.configure(text="Por favor, faça login no Google no navegador que acabou de abrir.", text_color="orange")
        threading.Thread(target=self._worker_gerar_token, daemon=True).start()

    def _worker_gerar_token(self):
        rclone_exe = os.path.join(BASE_DIR, "dependencias", "rclone.exe")
        comando = [rclone_exe, "authorize", "drive"]
        
        try:
            # creationflags=0x08000000 garante que o terminal CMD preto NÃO vai piscar na tela
            self.rclone_auth_process = subprocess.Popen(comando, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, creationflags=0x08000000)
            
            # Aguarda até 2 minutos para o utilizador autorizar
            saida, erro = self.rclone_auth_process.communicate(timeout=120)

            # A nossa captura cirúrgica: caça o bloco JSON exato no meio dos logs do Rclone
            match = re.search(r'\{.*"access_token".*\}', saida, re.DOTALL)
            
            if match:
                token_json = match.group(0)
                self.after(0, self._preencher_token_sucesso, token_json)
            else:
                erro_msg = "Autorização cancelada ou falhou."
                if "bind" in erro:
                    erro_msg = "Erro: A porta de autorização está ocupada. Feche processos Rclone zumbis."
                self.after(0, self._falha_gerar_token, erro_msg)
                
        except subprocess.TimeoutExpired:
            if hasattr(self, 'rclone_auth_process') and self.rclone_auth_process:
                self.rclone_auth_process.kill()
            self.after(0, self._falha_gerar_token, "Tempo limite excedido. Tenta novamente.")
        except Exception as e:
            self.after(0, self._falha_gerar_token, f"Erro ao executar Rclone local: {e}")
        finally:
            self.rclone_auth_process = None

    def _preencher_token_sucesso(self, token):
        """Preenche o campo de texto e volta o botão ao normal"""
        self.cs_rclone.delete(0, 'end')
        self.cs_rclone.insert(0, token)
        self.btn_gerar_rclone.configure(state="normal", text="✅ Autorizado com Sucesso!", fg_color="green")
        self.lbl_create_status.configure(text="Google Drive vinculado!", text_color="green")

    def _falha_gerar_token(self, erro):
        """Trata o erro se a pessoa fechar o navegador sem autorizar"""
        self.btn_gerar_rclone.configure(state="normal", text="🔗 Tentar Autorizar Novamente", fg_color="#cf8c00")
        self.lbl_create_status.configure(text=erro, text_color="red")

    def acao_criar_servidor(self):
        nome = self.cs_nome.get().strip()
        ts = self.cs_ts.get().strip()
        duckd = self.cs_duckd.get().strip()
        duckt = self.cs_duckt.get().strip()
        rclone = self.cs_rclone.get().strip()
        motor_tipo = self.combo_motor_tipo.get().strip()
        motor_versao = self.combo_motor_versao.get().strip()

        if not nome or not ts or not rclone:
            self.lbl_create_status.configure(text="Preencha nome, Tailscale Key e token do Google Drive!", text_color="red")
            return
        if not motor_versao or motor_versao in ("Carregando...", "Erro ao carregar", "Vazio"):
            self.lbl_create_status.configure(text="Aguarde carregar ou selecione uma versão válida!", text_color="red")
            return

        identificador_motor = f"{motor_tipo}-{motor_versao}"
        config_mundo = {
            "nome": self.cs_mundo_nome.get().strip() or "Temporada 1",
            "seed": self.cs_mundo_seed.get().strip(),
            "level_type": LABEL_PARA_LEVEL_TYPE.get(self.cs_mundo_tipo.get(), "default"),
            "generate_structures": self.var_cs_estruturas.get(),
            "hardcore": self.var_cs_hardcore.get(),
        }
        self.btn_criar_servidor.configure(state="disabled", text="Criando servidor...")
        self.lbl_create_status.configure(text=f"Salvando servidor ({identificador_motor})...", text_color="orange")

        def _worker():
            sucesso, codigo = criar_servidor(
                DB_URL, self.logged_uid, nome, ts, duckd, duckt, rclone, identificador_motor,
                config_mundo=config_mundo,
            )

            def _pos():
                self.btn_criar_servidor.configure(state="normal", text="Criar e Gerar Convite")
                if sucesso:
                    self.lbl_create_status.configure(text=f"Servidor criado! Convite: {codigo}", text_color="#2e7d32")
                    self.cs_nome.delete(0, 'end')
                    self.cs_ts.delete(0, 'end')
                    self.cs_duckd.delete(0, 'end')
                    self.cs_duckt.delete(0, 'end')
                    self.cs_rclone.delete(0, 'end')
                    self.cs_mundo_nome.delete(0, 'end')
                    self.cs_mundo_nome.insert(0, "Temporada 1")
                    self.cs_mundo_seed.delete(0, 'end')
                    self.cs_mundo_tipo.set(TIPOS_MUNDO_UI[0][0])
                    self.var_cs_estruturas.set(True)
                    self.var_cs_hardcore.set(False)
                    self.after(1000, self.carregar_hub)
                else:
                    self.lbl_create_status.configure(text=str(codigo), text_color="red")

            self.after(0, _pos)

        threading.Thread(target=_worker, daemon=True).start()

    def acao_resgatar_convite(self):
        codigo = self.js_codigo.get().strip()
        if not codigo: 
            self.lbl_join_status.configure(text="Introduz o código!", text_color="red")
            return
        sucesso, msg = resgatar_convite(DB_URL, self.logged_uid, codigo)
        if sucesso:
            self.lbl_join_status.configure(text=msg, text_color="green")
            self.js_codigo.delete(0, 'end')
            self.after(1000, self.carregar_hub)
        else: self.lbl_join_status.configure(text=msg, text_color="red")

    def confirmar_saida_servidor(self):
        if self.is_running:
            self.update_ui_status("Pára o servidor antes de sair!", "red")
            return
            
        janela_conf = ctk.CTkToplevel(self)
        self._aplicar_icone_janela(janela_conf)
        janela_conf.title("SAIR DO SERVIDOR")
        janela_conf.geometry("350x200")
        janela_conf.attributes("-topmost", True)
        
        ctk.CTkLabel(janela_conf, text="Sair do Servidor?", font=ctk.CTkFont(size=18, weight="bold"), text_color="#cf8c00").pack(pady=(20, 10))
        ctk.CTkLabel(janela_conf, text="Irás perder o acesso e precisarás\nde um novo convite para voltar.", justify="center").pack(pady=(0, 20))
        
        frame_btns = ctk.CTkFrame(janela_conf, fg_color="transparent")
        frame_btns.pack(fill="x", padx=20)
        
        ctk.CTkButton(frame_btns, text="Cancelar", fg_color="gray", command=janela_conf.destroy).pack(side="left", expand=True, padx=5)
        ctk.CTkButton(frame_btns, text="SAIR", fg_color="#cf8c00", hover_color="#a36e00", command=lambda: self.executar_saida_servidor(janela_conf)).pack(side="right", expand=True, padx=5)

    def executar_saida_servidor(self, janela):
        codigo = self.servidor_atual
        sucesso, msg = sair_do_servidor(DB_URL, self.logged_uid, codigo)
        janela.destroy()
        if sucesso:
            self.servidor_atual = ""
            self.cargo_atual = "membro"
            self.carregar_hub()
        else:
            self.update_ui_status(msg, "red")

    def confirmar_delecao_servidor(self):
        if self.is_running:
            self.update_ui_status("Pára o servidor antes de deletar!", THEME["danger_text"])
            return

        janela_conf = ctk.CTkToplevel(self)
        estilizar_modal(janela_conf, self, "DELETAR SERVIDOR", 370, 210, self._aplicar_icone_janela)

        ctk.CTkLabel(janela_conf, text="Tem certeza absoluta?", font=ui_font(18, "bold"), text_color=THEME["danger_text"]).pack(pady=(22, 8))
        ctk.CTkLabel(janela_conf, text="Isso apagará o servidor para TODOS os membros\ne não pode ser desfeito.", justify="center", font=ui_font(12), text_color=THEME["text_secondary"]).pack(pady=(0, 20))

        frame_btns = ctk.CTkFrame(janela_conf, fg_color="transparent")
        frame_btns.pack(fill="x", padx=22)

        criar_botao(frame_btns, text="Cancelar", variant="secondary", height=36, font_size=12, command=janela_conf.destroy).pack(side="left", expand=True, fill="x", padx=(0, 6))
        criar_botao(frame_btns, text="DELETAR TUDO", variant="danger", height=36, font_size=12, command=lambda: self.executar_delecao_servidor(janela_conf)).pack(side="right", expand=True, fill="x", padx=(6, 0))

    def executar_delecao_servidor(self, janela):
        codigo = self.servidor_atual
        sucesso, msg = deletar_servidor(DB_URL, codigo)
        janela.destroy()
        if sucesso:
            self.servidor_atual = ""
            self.cargo_atual = "membro"
            self.carregar_hub()
        else:
            self.update_ui_status(msg, "red")

    def abrir_lista_membros(self):
        codigo = self.servidor_atual
        if not codigo: return

        janela = ctk.CTkToplevel(self)
        estilizar_modal(janela, self, "Gerir Membros", 520, 510, self._aplicar_icone_janela)

        ctk.CTkLabel(janela, text="Gerir Membros", font=ui_font(18, "bold"), text_color=THEME["text_primary"]).pack(pady=(16, 4))
        lbl_status_membros = ctk.CTkLabel(janela, text="Carregando...", text_color=THEME["text_muted"], font=ui_font(12))
        lbl_status_membros.pack(pady=(0, 8))

        scroll_membros = ctk.CTkScrollableFrame(
            janela, fg_color=THEME["bg_surface"], border_width=1, border_color=THEME["border_subtle"], corner_radius=12
        )
        scroll_membros.pack(fill="both", expand=True, padx=18, pady=4)

        self.carregar_lista_membros(codigo, scroll_membros, lbl_status_membros, janela)
        criar_botao(janela, text="Fechar", variant="secondary", height=36, font_size=12, command=janela.destroy).pack(pady=(10, 16), padx=32, fill="x")

    def carregar_lista_membros(self, codigo, scroll_membros, lbl_status, janela=None):
        def _worker():
            sucesso, membros = obter_usuarios_servidor(DB_URL, codigo)
            def _render():
                if janela is not None and not janela.winfo_exists():
                    return
                for widget in scroll_membros.winfo_children():
                    widget.destroy()
                if not sucesso:
                    ctk.CTkLabel(scroll_membros, text="Erro ao carregar membros.", text_color="red").pack(pady=20)
                    return

                lbl_status.configure(text=f"{len(membros)} membro(s)", text_color="gray")
                for m in membros:
                    is_me = (m['uid'] == self.logged_uid)
                    cargo = m['cargo']
                    cor_cargo = "#cfa015" if cargo == "admin" else ("#3b82f6" if cargo == "editor" else "gray")
                    sub_email = f" ({m['email']})" if m.get('email') else ""
                    texto_membro = f"{m['nome']}{sub_email}\nCargo: {cargo.upper()}"

                    frame_user = ctk.CTkFrame(
                        scroll_membros,
                        fg_color="#2b2b2b" if cargo in ("admin", "editor") else "transparent",
                        border_width=1 if is_me else 0,
                    )
                    frame_user.pack(fill="x", pady=3, padx=2)

                    ctk.CTkLabel(frame_user, text=texto_membro, text_color=cor_cargo, justify="left").pack(side="left", anchor="w", padx=10, pady=6)

                    if not is_me:
                        frame_btns = ctk.CTkFrame(frame_user, fg_color="transparent")
                        frame_btns.pack(side="right", padx=8)

                        if cargo == "membro":
                            ctk.CTkButton(
                                frame_btns, text="Editor", width=58, height=26,
                                fg_color="#1f538d", hover_color="#14375e",
                                command=lambda alvo_uid=m['uid'], alvo_nome=m['nome']: self.acao_alterar_cargo_membro(alvo_uid, alvo_nome, "editor", codigo, scroll_membros, lbl_status, janela)
                            ).pack(side="left", padx=2)
                        elif cargo == "editor":
                            ctk.CTkButton(
                                frame_btns, text="Membro", width=62, height=26,
                                fg_color="#52525b", hover_color="#3f3f46",
                                command=lambda alvo_uid=m['uid'], alvo_nome=m['nome']: self.acao_alterar_cargo_membro(alvo_uid, alvo_nome, "membro", codigo, scroll_membros, lbl_status, janela)
                            ).pack(side="left", padx=2)

                        if cargo != "admin":
                            ctk.CTkButton(
                                frame_btns, text="Admin", width=56, height=26,
                                fg_color="#cfa015", hover_color="#9e7b10", text_color="black",
                                command=lambda alvo_uid=m['uid'], alvo_nome=m['nome']: self.acao_alterar_cargo_membro(alvo_uid, alvo_nome, "admin", codigo, scroll_membros, lbl_status, janela)
                            ).pack(side="left", padx=2)

                        ctk.CTkButton(
                            frame_btns, text="Excluir", width=58, height=26,
                            fg_color="#8b0000", hover_color="#5e0000",
                            command=lambda alvo_uid=m['uid'], alvo_nome=m['nome']: self.acao_expulsar_membro(alvo_uid, alvo_nome, codigo, scroll_membros, lbl_status, janela)
                        ).pack(side="left", padx=2)

            self.after(0, _render)

        threading.Thread(target=_worker, daemon=True).start()

    def acao_alterar_cargo_membro(self, alvo_uid, alvo_nome, novo_cargo, codigo, scroll_membros, lbl_status, janela=None):
        lbl_status.configure(text=f"Atualizando cargo de {alvo_nome}...", text_color="orange")
        def _worker():
            sucesso, msg = definir_cargo_membro(DB_URL, alvo_uid, codigo, novo_cargo)
            if sucesso:
                registrar_log_atividade(DB_URL, codigo, self.logged_name, f"definiu {alvo_nome} como {novo_cargo}")
            def _pos():
                if janela is not None and not janela.winfo_exists():
                    return
                lbl_status.configure(text=msg, text_color="#2e7d32" if sucesso else "red")
                if sucesso:
                    self.carregar_lista_membros(codigo, scroll_membros, lbl_status, janela)
            self.after(0, _pos)
        threading.Thread(target=_worker, daemon=True).start()

    def acao_promover_membro(self, alvo_uid, codigo, scroll_membros, lbl_status):
        self.acao_alterar_cargo_membro(alvo_uid, alvo_uid, "admin", codigo, scroll_membros, lbl_status)

    def acao_expulsar_membro(self, alvo_uid, alvo_nome, codigo, scroll_membros, lbl_status, janela=None):
        lbl_status.configure(text=f"Removendo {alvo_nome}...", text_color="orange")
        def _worker():
            sucesso, msg = expulsar_membro(DB_URL, alvo_uid, codigo)
            if sucesso:
                registrar_log_atividade(DB_URL, codigo, self.logged_name, f"removeu membro {alvo_nome}")
            def _pos():
                if janela is not None and not janela.winfo_exists():
                    return
                lbl_status.configure(text=msg, text_color="#2e7d32" if sucesso else "red")
                if sucesso:
                    self.carregar_lista_membros(codigo, scroll_membros, lbl_status, janela)
            self.after(0, _pos)
        threading.Thread(target=_worker, daemon=True).start()

    def abrir_editor_properties(self):
        codigo = self.servidor_atual
        pasta_server = os.path.join(BASE_DIR, "ambiente_teste")
        os.makedirs(pasta_server, exist_ok=True)
        caminho_props = os.path.join(pasta_server, "server.properties")

        defaults = {
            "white-list": "false",
            "online-mode": "true",
            "pvp": "true",
            "difficulty": "normal",
            "gamemode": "survival",
            "max-players": "20",
            "motd": "Servidor Relay",
        }

        def _ler_props_do_texto(texto_bruto):
            valores = dict(defaults)
            for linha in texto_bruto.splitlines():
                if "=" in linha and not linha.strip().startswith("#"):
                    k, v = linha.split("=", 1)
                    chave = k.strip()
                    if chave in valores:
                        valores[chave] = v.strip()
            return valores

        def _aplicar_props_no_texto(texto_base, novas_props):
            restantes = dict(novas_props)
            linhas_out = []
            for linha in texto_base.splitlines():
                if "=" in linha and not linha.strip().startswith("#"):
                    chave = linha.split("=", 1)[0].strip()
                    if chave in restantes:
                        linhas_out.append(f"{chave}={restantes.pop(chave)}")
                        continue
                linhas_out.append(linha)
            for k, v in restantes.items():
                linhas_out.append(f"{k}={v}")
            return "\n".join(linhas_out) + "\n"

        texto_inicial = ""
        if os.path.exists(caminho_props):
            with open(caminho_props, "r", encoding="utf-8", errors="replace") as f:
                texto_inicial = f.read()
        else:
            texto_inicial = "\n".join(f"{k}={v}" for k, v in defaults.items()) + "\n"

        props = _ler_props_do_texto(texto_inicial)

        janela = ctk.CTkToplevel(self)
        estilizar_modal(janela, self, "Editor de server.properties", 470, 620, self._aplicar_icone_janela)

        # Cabeçalho + Toggle Modo Avançado
        frame_topo = ctk.CTkFrame(janela, fg_color="transparent")
        frame_topo.pack(fill="x", padx=20, pady=(16, 8))
        ctk.CTkLabel(frame_topo, text="server.properties", font=ui_font(18, "bold"), text_color=THEME["text_primary"]).pack(side="left")

        var_modo_avancado = ctk.BooleanVar(value=False)
        sw_avancado = ctk.CTkSwitch(
            frame_topo,
            text="Modo Avançado (Arquivo Bruto)",
            variable=var_modo_avancado,
            font=ctk.CTkFont(size=11),
        )
        sw_avancado.pack(side="right")

        lbl_props_status = ctk.CTkLabel(janela, text="", text_color="gray", font=ctk.CTkFont(size=12))
        lbl_props_status.pack(anchor="w", padx=20, pady=(0, 4))

        # Container principal alternável (Visual vs Bruto)
        frame_conteudo = ctk.CTkFrame(janela, fg_color="transparent")
        frame_conteudo.pack(fill="both", expand=True, padx=20, pady=(0, 8))

        # --- MODO VISUAL ---
        frame_visual = ctk.CTkFrame(frame_conteudo, fg_color="transparent")
        frame_visual.pack(fill="both", expand=True)

        frame_switches = ctk.CTkFrame(frame_visual)
        frame_switches.pack(fill="x", pady=(4, 10))

        var_whitelist = ctk.BooleanVar(value=(props["white-list"].lower() == "true"))
        ctk.CTkSwitch(frame_switches, text="Whitelist (white-list)", variable=var_whitelist).pack(pady=(10, 6), padx=14, anchor="w")

        var_online = ctk.BooleanVar(value=(props["online-mode"].lower() == "true"))
        ctk.CTkSwitch(frame_switches, text="Online Mode (Original = On / Pirata = Off)", variable=var_online).pack(pady=6, padx=14, anchor="w")

        var_pvp = ctk.BooleanVar(value=(props["pvp"].lower() == "true"))
        ctk.CTkSwitch(frame_switches, text="PvP entre jogadores (pvp)", variable=var_pvp).pack(pady=(6, 10), padx=14, anchor="w")

        ctk.CTkLabel(frame_visual, text="Dificuldade (difficulty):", font=ctk.CTkFont(size=12)).pack(anchor="w", pady=(2, 2))
        combo_diff = ctk.CTkOptionMenu(frame_visual, values=["peaceful", "easy", "normal", "hard"])
        combo_diff.set(props["difficulty"] if props["difficulty"] in ("peaceful", "easy", "normal", "hard") else "normal")
        combo_diff.pack(fill="x", pady=(0, 8))

        ctk.CTkLabel(frame_visual, text="Modo de Jogo (gamemode):", font=ctk.CTkFont(size=12)).pack(anchor="w", pady=(2, 2))
        combo_gamemode = ctk.CTkOptionMenu(frame_visual, values=["survival", "creative", "adventure", "spectator"])
        combo_gamemode.set(props["gamemode"] if props["gamemode"] in ("survival", "creative", "adventure", "spectator") else "survival")
        combo_gamemode.pack(fill="x", pady=(0, 8))

        ctk.CTkLabel(frame_visual, text="Máximo de Jogadores (max-players):", font=ctk.CTkFont(size=12)).pack(anchor="w", pady=(2, 2))
        entry_max = ctk.CTkEntry(frame_visual, placeholder_text="ex: 20")
        entry_max.insert(0, props["max-players"])
        entry_max.pack(fill="x", pady=(0, 8))

        ctk.CTkLabel(frame_visual, text="Mensagem do Servidor (motd):", font=ctk.CTkFont(size=12)).pack(anchor="w", pady=(2, 2))
        entry_motd = ctk.CTkEntry(frame_visual, placeholder_text="Nome exibido na lista do Minecraft")
        entry_motd.insert(0, props["motd"])
        entry_motd.pack(fill="x", pady=(0, 8))

        # --- MODO AVANÇADO (ARQUIVO BRUTO) ---
        frame_bruto = ctk.CTkFrame(frame_conteudo, fg_color="transparent")
        txt_bruto = ctk.CTkTextbox(frame_bruto, font=("Consolas", 11), wrap="none")
        txt_bruto.pack(fill="both", expand=True)
        txt_bruto.insert("1.0", texto_inicial)

        estado_texto = {"base": texto_inicial}

        def _coletar_visual():
            max_str = entry_max.get().strip()
            if not max_str.isdigit() or int(max_str) <= 0:
                return None, "Máximo de jogadores deve ser um número inteiro positivo."
            return {
                "white-list": "true" if var_whitelist.get() else "false",
                "online-mode": "true" if var_online.get() else "false",
                "pvp": "true" if var_pvp.get() else "false",
                "difficulty": combo_diff.get().strip(),
                "gamemode": combo_gamemode.get().strip(),
                "max-players": max_str,
                "motd": entry_motd.get().strip(),
            }, ""

        def alternar_modo():
            if var_modo_avancado.get():
                # Visual -> Bruto
                vis, _ = _coletar_visual()
                if vis:
                    estado_texto["base"] = _aplicar_props_no_texto(estado_texto["base"], vis)
                txt_bruto.delete("1.0", "end")
                txt_bruto.insert("1.0", estado_texto["base"])
                frame_visual.pack_forget()
                frame_bruto.pack(fill="both", expand=True)
            else:
                # Bruto -> Visual
                estado_texto["base"] = txt_bruto.get("1.0", "end-1c")
                atualizados = _ler_props_do_texto(estado_texto["base"])
                var_whitelist.set(atualizados["white-list"].lower() == "true")
                var_online.set(atualizados["online-mode"].lower() == "true")
                var_pvp.set(atualizados["pvp"].lower() == "true")
                if atualizados["difficulty"] in ("peaceful", "easy", "normal", "hard"):
                    combo_diff.set(atualizados["difficulty"])
                if atualizados["gamemode"] in ("survival", "creative", "adventure", "spectator"):
                    combo_gamemode.set(atualizados["gamemode"])
                entry_max.delete(0, "end")
                entry_max.insert(0, atualizados["max-players"])
                entry_motd.delete(0, "end")
                entry_motd.insert(0, atualizados["motd"])
                frame_bruto.pack_forget()
                frame_visual.pack(fill="both", expand=True)

        sw_avancado.configure(command=alternar_modo)

        btn_salvar = ctk.CTkButton(janela, text="Salvar e Sincronizar (Google Drive)", fg_color="#2e7d32", hover_color="#1b5e20", height=40)
        btn_salvar.pack(pady=(4, 16), fill="x", padx=20)

        def acao_salvar():
            if var_modo_avancado.get():
                conteudo_final = txt_bruto.get("1.0", "end-1c")
                if not conteudo_final.endswith("\n"):
                    conteudo_final += "\n"
            else:
                vis, err = _coletar_visual()
                if not vis:
                    lbl_props_status.configure(text=err, text_color="red")
                    return
                conteudo_final = _aplicar_props_no_texto(estado_texto["base"], vis)

            try:
                with open(caminho_props, "w", encoding="utf-8") as f:
                    f.write(conteudo_final)
            except OSError as e:
                lbl_props_status.configure(text=f"Erro ao gravar arquivo: {e}", text_color="red")
                return

            btn_salvar.configure(state="disabled", text="Sincronizando com o Google Drive...")
            lbl_props_status.configure(text="Salvo localmente. Enviando para a nuvem...", text_color="orange")

            def _worker_push():
                ok, msg = sincronizar_server_properties_push(codigo, callback_status=self.update_ui_status)
                if ok:
                    registrar_log_atividade(DB_URL, codigo, self.logged_name, "alterou server.properties")

                def _pos():
                    if not janela.winfo_exists():
                        return
                    if ok:
                        lbl_props_status.configure(text="Salvo e sincronizado com o Google Drive!", text_color="#2e7d32")
                        janela.after(1200, janela.destroy)
                    else:
                        btn_salvar.configure(state="normal", text="Salvar e Sincronizar (Google Drive)")
                        lbl_props_status.configure(text=f"Salvo local, erro no Drive: {msg}", text_color="red")

                self.after(0, _pos)

            threading.Thread(target=_worker_push, daemon=True).start()

        btn_salvar.configure(command=acao_salvar)

    def copiar_codigo(self):
        codigo = self.servidor_atual
        if codigo:
            self.clipboard_clear()
            self.clipboard_append(codigo)
            self.btn_codigo_copia.configure(text=f"Copiado: {codigo}")
            self.after(2000, lambda: self.btn_codigo_copia.configure(text=f"Código de Convite: {self.servidor_atual}"))

    def copiar_ip_servidor(self):
        dominio = self.duckdns_atual
        if not dominio:
            return
        endereco = dominio if dominio.endswith(".duckdns.org") else f"{dominio}.duckdns.org"
        self.clipboard_clear()
        self.clipboard_append(endereco)
        self.btn_copiar_ip.configure(text="Copiado!", fg_color="#2e7d32", hover_color="#1b5e20")
        self.after(2000, lambda: self.btn_copiar_ip.configure(text="Copiar IP", fg_color="#1f538d", hover_color="#14375e"))

    def acao_deletar_mundo(self):
        if self.is_running: return
        sucesso = deletar_mundo_local()
        msg = "Mundo deletado localmente." if sucesso else "Pasta world não encontrada."
        cor = "green" if sucesso else "orange"
        self.update_ui_status(msg, cor)

    def acao_baixar_mundo_manual(self):
        if self.is_running: return
        if hasattr(self, "btn_download") and self.btn_download.winfo_exists():
            self.btn_download.configure(state="disabled")
        threading.Thread(target=self._worker_sync_manual, args=("pull_world",), daemon=True).start()

    def acao_forcar_upload_admin(self):
        if self.is_running: return
        threading.Thread(target=self._worker_sync_manual, args=("push_admin",), daemon=True).start()

    def _worker_sync_manual(self, modo):
        sincronizacao_manual(self.servidor_atual, modo, callback_status=self.update_ui_status)
        def _reativar():
            if hasattr(self, "btn_download") and self.btn_download.winfo_exists():
                self.btn_download.configure(state="normal")
        self.after(0, _reativar)

    def acao_abrir_pasta(self):
        server_dir = os.path.join(BASE_DIR, "ambiente_teste")
        if not os.path.exists(server_dir): os.makedirs(server_dir)
        os.startfile(server_dir)

    def voltar_para_hub(self):
        if self.is_running:
            self.update_ui_status("Pare o servidor antes de sair!", "red")
            return
        self.parar_radar_servidor()
        usuario = self.logged_name
        codigo = self.servidor_atual
        estava_na_fila = self.na_fila

        self.servidor_atual = ""
        self.versao_atual = ""
        self.duckdns_atual = ""
        self.cargo_atual = "membro"
        self.na_fila = False

        def _limpar_saida():
            if usuario and codigo and estava_na_fila:
                try:
                    sair_do_relay(usuario, codigo)
                except Exception:
                    pass
            else:
                try:
                    restaurar_perfil_original(BASE_DIR)
                except Exception:
                    pass

        threading.Thread(target=_limpar_saida, daemon=True).start()
        self.carregar_hub()

    def forcar_destravamento(self):
        if self.servidor_atual:
            codigo = self.servidor_atual
            def _worker():
                release_firebase_lock(codigo)
                self.update_ui_status("Servidor destravado à força com sucesso!", "green")
            threading.Thread(target=_worker, daemon=True).start()

    def forcar_encerramento(self):
        if self.is_running:
            self.update_ui_status("AGUARDE! Salvando mapa...", "red")
            self.stop_orchestrator() 
            self.after(1000, self.aguardar_encerramento)
        else: self.encerrar_de_vez()

    def aguardar_encerramento(self):
        if self.is_running: self.after(1000, self.aguardar_encerramento)
        else: self.encerrar_de_vez()

    def encerrar_de_vez(self):
        self.parar_radar_servidor()
        if self.logged_name and self.servidor_atual:
            try: sair_do_relay(self.logged_name, self.servidor_atual)
            except Exception: pass
        else:
            try: restaurar_perfil_original(BASE_DIR)
            except Exception: pass
        try: subprocess.run(["taskkill", "/IM", "tailscale-ipn.exe", "/F"], creationflags=0x08000000)
        except Exception: pass
        try:
            if self.tray_icon:
                self.tray_icon.stop()
        except Exception: pass
        self.destroy()
        os._exit(0)

    def get_available_motores(self):
        """Lê os motores disponíveis na pasta de dependências."""
        dir_motores = os.path.join(BASE_DIR, "dependencias", "motores")
        if not os.path.exists(dir_motores): 
            os.makedirs(dir_motores)
        pastas = [nome for nome in os.listdir(dir_motores) if os.path.isdir(os.path.join(dir_motores, nome))]
        return pastas if pastas else ["Vazio"]

_SINGLE_INSTANCE_MUTEX = None
_MUTEX_NAME = "Local\\RelayOrchestratorSingleInstanceMutex"
_ERROR_ALREADY_EXISTS = 183


def adquirir_trava_instancia_unica(nome_mutex: str = _MUTEX_NAME) -> bool:
    """
    Garante que apenas uma instância do Relay esteja aberta no computador
    usando um Mutex nomeado do Windows.
    Retorna True se esta for a única instância; False se já houver outra aberta.
    """
    global _SINGLE_INSTANCE_MUTEX
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.CreateMutexW(None, False, nome_mutex)
        last_error = ctypes.get_last_error()
        if not handle:
            return True
        if last_error == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        _SINGLE_INSTANCE_MUTEX = handle
        return True
    except Exception:
        return True


def _avisar_ja_em_execucao():
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(
                0,
                "O Relay já está em execução neste computador.\n\n"
                "Verifique a barra de tarefas ou o ícone na bandeja do sistema.",
                "Relay já está aberto",
                0x40,  # MB_ICONINFORMATION
            )
        except Exception:
            pass


if __name__ == "__main__":
    if not adquirir_trava_instancia_unica():
        _avisar_ja_em_execucao()
        sys.exit(0)
    app = RelayLauncher()
    app.mainloop()