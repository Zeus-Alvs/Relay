"""Testes automatizados de UI Desktop para o RelayLauncher (CustomTkinter).

Nota: Cypress testa apenas páginas web em navegador. Como o Relay é um aplicativo
desktop nativo (CustomTkinter/Tkinter), esta suíte instancia a interface real do
RelayLauncher com dependências externas mockadas, percorre todas as telas e modais,
valida hierarquia de botões, estados de permissão, tema e ausência de exceções.
"""

import os
import sys
import unittest
from unittest.mock import patch

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import ui_theme
import launcher


def _coletar_textos_botoes(widget):
    """Coleta recursivamente o texto de todos os botões CTkButton dentro de um widget."""
    textos = []
    for child in widget.winfo_children():
        if isinstance(child, launcher.ctk.CTkButton):
            try:
                textos.append(str(child.cget("text")))
            except Exception:
                pass
        textos.extend(_coletar_textos_botoes(child))
    return textos


class TestUiTheme(unittest.TestCase):
    def test_paleta_sem_roxo(self):
        # Garante que nenhum token usa roxo (R alto + B alto com G baixo)
        for nome, valor in ui_theme.THEME.items():
            if isinstance(valor, str) and valor.startswith("#") and len(valor) == 7:
                r = int(valor[1:3], 16)
                g = int(valor[3:5], 16)
                b = int(valor[5:7], 16)
                is_purple = (r > 90 and b > 120 and g < min(r, b) - 30)
                self.assertFalse(is_purple, f"Token '{nome}' ({valor}) não deve ser roxo")


class TestRelayDesktopUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patchers = [
            patch.object(launcher.RelayLauncher, "iniciar_tray", return_value=None),
            patch.object(launcher.RelayLauncher, "check_saved_session", return_value=None),
            patch.object(launcher.RelayLauncher, "iniciar_radar_servidor", return_value=None),
            patch.object(launcher.RelayLauncher, "loop_verificacao_overlay", return_value=None),
            patch.object(launcher, "obter_servidores_do_usuario", return_value=[]),
            patch.object(launcher, "obter_mundos_servidor", return_value=("temporada_1", {
                "temporada_1": {"nome": "Temporada 1", "seed": "", "level_type": "default", "criado_em": "2026-12-03 20:00", "inicializado": True}
            })),
            patch.object(launcher, "obter_logs_atividade", return_value=(True, [])),
            patch.object(launcher, "obter_manifesto_conteudo", return_value=(True, {})),
            patch.object(launcher, "buscar_modrinth_paginado", return_value=(True, [], 0, "")),
            patch.object(launcher, "listar_versoes", return_value=["1.21.4", "1.21.1"]),
        ]
        for p in cls.patchers:
            p.start()

        cls.app = launcher.RelayLauncher()
        cls.app.withdraw()
        cls.app.logged_uid = "uid-teste"
        cls.app.logged_name = "Tester"
        cls.app.logged_email = "tester@relay.local"
        cls.app.update_idletasks()

    @classmethod
    def tearDownClass(cls):
        try:
            if cls.app._pulse_job is not None:
                cls.app.after_cancel(cls.app._pulse_job)
        except Exception:
            pass
        try:
            cls.app.destroy()
        except Exception:
            pass
        for p in reversed(cls.patchers):
            p.stop()

    def test_banner_gradiente_carregado(self):
        self.assertIsNotNone(self.app.welcome_banner)

    def test_navegacao_telas_principais_sem_erro(self):
        for frame in (
            self.app.frame_welcome,
            self.app.frame_register,
            self.app.frame_login,
            self.app.frame_hub,
            self.app.frame_join_server,
            self.app.frame_create_server,
            self.app.frame_dashboard,
        ):
            self.app.show_frame(frame)
            self.app.update_idletasks()

        # Renderiza cards interativos no Hub
        self.app._renderizar_hub_servidores([
            {"codigo": "ABC123", "nome": "Survival BR", "cargo": "admin", "versao": "Fabric-1.21.4"},
            {"codigo": "XYZ789", "nome": "Vanilla Amigos", "cargo": "membro", "versao": "Vanilla-1.21.4"},
        ])
        self.app.update_idletasks()
        self.assertEqual(len(self.app.scroll_servidores.winfo_children()), 2)

    def test_dashboard_botoes_modrinth_por_motor_e_cargo(self):
        # Admin + Fabric -> Mods e Conteúdo habilitado na tela principal
        self.app.abrir_dashboard("SRV001", "Fabric Server", "admin", "Fabric-1.21.4")
        self.app.update_idletasks()
        self.assertEqual(self.app.btn_conteudo_dash.cget("text"), "Mods e Conteúdo")
        self.assertEqual(self.app.btn_conteudo_dash.cget("state"), "normal")

        # Editor + Paper -> Plugins e Texturas habilitado
        self.app.abrir_dashboard("SRV002", "Paper Server", "editor", "Paper-1.21.4")
        self.app.update_idletasks()
        self.assertEqual(self.app.btn_conteudo_dash.cget("text"), "Plugins e Texturas")
        self.assertEqual(self.app.btn_conteudo_dash.cget("state"), "normal")

        # Membro + Vanilla -> Texturas (Modrinth) desabilitado
        self.app.abrir_dashboard("SRV003", "Vanilla Server", "membro", "Vanilla-1.21.4")
        self.app.update_idletasks()
        self.assertEqual(self.app.btn_conteudo_dash.cget("text"), "Texturas (Modrinth)")
        self.assertEqual(self.app.btn_conteudo_dash.cget("state"), "disabled")

    def test_radar_status_pulse_online_iniciando_offline(self):
        self.app.abrir_dashboard("SRV001", "Fabric Server", "admin", "Fabric-1.21.4")
        self.app._aplicar_estado_radar("SRV001", "ONLINE", "OutroHost", ["Tester"])
        self.app.update_idletasks()
        self.assertEqual(self.app.lbl_server_state.cget("text"), "Online")
        self.assertIsNotNone(self.app._pulse_colors)

        self.app._aplicar_estado_radar("SRV001", "OFFLINE", "", [])
        self.app.update_idletasks()
        self.assertEqual(self.app.lbl_server_state.cget("text"), "Offline")
        self.assertIsNone(self.app._pulse_colors)
        # Botão Stop deve ficar oculto quando servidor não está rodando localmente
        self.assertEqual(self.app.btn_stop.winfo_manager(), "")
        self.app._atualizar_visibilidade_stop(True, habilitado=True)
        self.app.update_idletasks()
        self.assertEqual(self.app.btn_stop.winfo_manager(), "pack")
        self.app._atualizar_visibilidade_stop(False)
        self.assertEqual(self.app.btn_stop.winfo_manager(), "")

        # Fila enxuta: scrollbar oculta com <= 5 jogadores e visível com > 5
        self.app._renderizar_fila_ui(["U1", "U2", "U3"])
        self.assertEqual(self.app.scroll_fila._scrollbar.winfo_manager(), "")
        self.app._renderizar_fila_ui(["U1", "U2", "U3", "U4", "U5", "U6"])
        self.assertEqual(self.app.scroll_fila._scrollbar.winfo_manager(), "grid")

    def test_modal_configuracoes_hierarquia_botoes_admin(self):
        self.app.abrir_dashboard("SRV001", "Fabric Server", "admin", "Fabric-1.21.4")
        self.app.abrir_janela_configuracoes()
        self.app.update_idletasks()

        toplevels = [w for w in self.app.winfo_children() if isinstance(w, launcher.ctk.CTkToplevel)]
        self.assertTrue(len(toplevels) >= 1)
        cfg_win = toplevels[-1]
        textos = _coletar_textos_botoes(cfg_win)

        self.assertIn("Console ao Vivo (Host)", textos)
        self.assertIn("Mundos (Temporadas)", textos)
        self.assertIn("Trocar Motor / Versão", textos)
        self.assertIn("Forçar Destravamento do Lock", textos)
        self.assertIn("Forçar Upload de Configs e Mapa (Drive)", textos)
        # Upload forçado deve vir imediatamente após o destravamento de lock
        idx_lock = textos.index("Forçar Destravamento do Lock")
        idx_upload = textos.index("Forçar Upload de Configs e Mapa (Drive)")
        self.assertEqual(idx_upload, idx_lock + 1)
        # Modrinth não deve estar duplicado dentro de Configurações
        self.assertNotIn("Gerenciar Conteúdo (Modrinth)", textos)
        cfg_win.destroy()

    def test_abertura_modais_principais_sem_erro(self):
        self.app.abrir_dashboard("SRV001", "Fabric Server", "admin", "Fabric-1.21.4")
        self.app.abrir_gerenciador_mundos()
        self.app.abrir_modal_trocar_motor()
        self.app.abrir_console_ao_vivo()
        self.app.abrir_historico_atividades()
        self.app.abrir_gerenciador_conteudo()
        self.app.update_idletasks()

        toplevels = [w for w in self.app.winfo_children() if isinstance(w, launcher.ctk.CTkToplevel)]
        self.assertGreaterEqual(len(toplevels), 5)
        for win in toplevels:
            try:
                win.destroy()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
