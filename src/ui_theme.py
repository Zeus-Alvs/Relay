"""Sistema de design e componentes visuais modernos para o Relay Desktop (CustomTkinter).

Paleta Obsidian Slate + Cobalt/Cyan + Emerald (sem roxo, sem emojis como ícones).
"""

import os
import customtkinter as ctk
from PIL import Image, ImageDraw

# ============================================
# TOKENS DE COR — OBSIDIAN SLATE + COBALT + EMERALD
# ============================================
THEME = {
    # Superfícies em camadas (profundidade sem poluição visual)
    "bg_app": "#090D16",
    "bg_surface": "#0F1624",
    "bg_card": "#141D2F",
    "bg_card_hover": "#1A253B",
    "bg_elevated": "#1D2A42",
    "bg_input": "#0C1220",
    "bg_inner": "#0B111E",

    # Bordas sutis (efeito glass-edge 1px)
    "border_subtle": "#1E2B42",
    "border_strong": "#2D3F5E",
    "border_focus": "#3B82F6",
    "border_accent": "#2563EB",

    # Ações semânticas
    "primary": "#2563EB",
    "primary_hover": "#1D4ED8",
    "primary_soft": "#132347",
    "primary_text": "#60A5FA",

    "cyan": "#0284C7",
    "cyan_light": "#38BDF8",

    "success": "#059669",
    "success_hover": "#047857",
    "success_soft": "#0B2922",
    "success_text": "#34D399",

    "warning": "#D97706",
    "warning_hover": "#B45309",
    "warning_soft": "#2B1E08",
    "warning_text": "#FBBF24",

    "danger": "#DC2626",
    "danger_hover": "#B91C1C",
    "danger_soft": "#2A1215",
    "danger_soft_hover": "#3D181D",
    "danger_text": "#F87171",

    "secondary": "#1A2438",
    "secondary_hover": "#23314C",
    "ghost_hover": "#162033",

    # Tipografia
    "text_primary": "#F8FAFC",
    "text_secondary": "#94A3B8",
    "text_muted": "#64748B",
    "text_disabled": "#475569",

    # Estados de servidor
    "dot_online": ("#10B981", "#34D399"),
    "dot_starting": ("#F59E0B", "#FCD34D"),
    "dot_offline": ("#64748B", "#64748B"),
}

FONT_FAMILY = "Segoe UI"
FONT_MONO = "Consolas"


def font(size=13, weight="normal", mono=False):
    return ctk.CTkFont(
        family=FONT_MONO if mono else FONT_FAMILY,
        size=int(round(size)),
        weight=weight,
    )


def criar_banner_gradiente(width, height, cor_inicio=(15, 29, 58), cor_fim=(14, 52, 92), radius=14):
    """Gera uma imagem PIL com gradiente horizontal suave (azul/ardósia, sem roxo) e borda sutil."""
    try:
        img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        grad = Image.new("RGBA", (width, height), (0, 0, 0, 255))
        draw_g = ImageDraw.Draw(grad)
        for x in range(width):
            t = x / max(width - 1, 1)
            r = int(cor_inicio[0] + (cor_fim[0] - cor_inicio[0]) * t)
            g = int(cor_inicio[1] + (cor_fim[1] - cor_inicio[1]) * t)
            b = int(cor_inicio[2] + (cor_fim[2] - cor_inicio[2]) * t)
            draw_g.line([(x, 0), (x, height)], fill=(r, g, b, 255))

        # Linha superior especular sutil (efeito glassmorphism)
        draw_g.line([(0, 0), (width, 0)], fill=(96, 165, 250, 70))

        mask = Image.new("L", (width, height), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, width - 1, height - 1], radius=radius, fill=255)
        img.paste(grad, (0, 0), mask)

        return ctk.CTkImage(light_image=img, dark_image=img, size=(width, height))
    except Exception:
        return None


def carregar_logo_app(base_dir, current_dir=None, size=44):
    """Carrega o ícone oficial do Relay como CTkImage de alta nitidez."""
    candidatos = []
    if current_dir:
        candidatos.append(os.path.join(current_dir, "relay_ico.ico"))
    candidatos.append(os.path.join(base_dir, "relay_ico.ico"))
    candidatos.append(os.path.join(base_dir, "src", "relay_ico.ico"))
    candidatos.append(os.path.join(base_dir, "webfront", "public", "relay_ico.png"))
    for caminho in candidatos:
        if caminho and os.path.exists(caminho):
            try:
                with Image.open(caminho) as raw:
                    img = raw.convert("RGBA").resize((size * 2, size * 2), Image.Resampling.LANCZOS)
                return ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
            except Exception:
                continue
    return None


def aplicar_focus_ring(entry):
    """Adiciona destaque de borda suave quando um CTkEntry recebe/perde foco."""
    def _on_in(_e):
        try:
            entry.configure(border_color=THEME["border_focus"])
        except Exception:
            pass

    def _on_out(_e):
        try:
            entry.configure(border_color=THEME["border_subtle"])
        except Exception:
            pass

    entry.bind("<FocusIn>", _on_in, add="+")
    entry.bind("<FocusOut>", _on_out, add="+")
    return entry


def aplicar_hover_card(card, bg_normal=None, bg_hover=None, border_normal=None, border_hover=None, on_click=None):
    """Adiciona micro-interação de hover (borda + superfície) e clique opcional em um card."""
    bg_n = bg_normal or THEME["bg_card"]
    bg_h = bg_hover or THEME["bg_card_hover"]
    bd_n = border_normal or THEME["border_subtle"]
    bd_h = border_hover or THEME["border_strong"]

    def _enter(_e):
        try:
            card.configure(fg_color=bg_h, border_color=bd_h)
        except Exception:
            pass

    def _leave(_e):
        try:
            # Evita flicker quando o ponteiro entra em um filho do mesmo card
            x, y = card.winfo_pointerxy()
            rx, ry = card.winfo_rootx(), card.winfo_rooty()
            if rx <= x <= rx + card.winfo_width() and ry <= y <= ry + card.winfo_height():
                return
            card.configure(fg_color=bg_n, border_color=bd_n)
        except Exception:
            pass

    def _bind_recursive(widget):
        widget.bind("<Enter>", _enter, add="+")
        widget.bind("<Leave>", _leave, add="+")
        if on_click is not None:
            try:
                widget.configure(cursor="hand2")
            except Exception:
                pass
            widget.bind("<Button-1>", lambda _e: on_click(), add="+")
        for child in widget.winfo_children():
            _bind_recursive(child)

    _bind_recursive(card)
    return card


def criar_card(master, corner_radius=12, border_color=None, fg_color=None, **kwargs):
    """Cria um container elevado com borda glass-edge de 1px."""
    return ctk.CTkFrame(
        master,
        fg_color=fg_color or THEME["bg_card"],
        border_width=1,
        border_color=border_color or THEME["border_subtle"],
        corner_radius=corner_radius,
        **kwargs,
    )


def criar_input(master, placeholder_text="", height=40, show="", font_obj=None, justify="left", **kwargs):
    """Cria um campo de entrada padronizado com fundo recuado e focus ring automático."""
    entry = ctk.CTkEntry(
        master,
        placeholder_text=placeholder_text,
        height=height,
        show=show,
        justify=justify,
        fg_color=THEME["bg_input"],
        border_width=1,
        border_color=THEME["border_subtle"],
        text_color=THEME["text_primary"],
        placeholder_text_color=THEME["text_muted"],
        corner_radius=9,
        font=font_obj or font(13),
        **kwargs,
    )
    return aplicar_focus_ring(entry)


def criar_option_menu(master, values, command=None, width=185, height=34, state="normal"):
    """Cria um CTkOptionMenu alinhado ao tema escuro profissional."""
    return ctk.CTkOptionMenu(
        master,
        values=values,
        command=command,
        width=width,
        height=height,
        state=state,
        fg_color=THEME["bg_input"],
        button_color=THEME["secondary"],
        button_hover_color=THEME["secondary_hover"],
        dropdown_fg_color=THEME["bg_surface"],
        dropdown_hover_color=THEME["bg_elevated"],
        dropdown_text_color=THEME["text_primary"],
        text_color=THEME["text_primary"],
        corner_radius=8,
        font=font(12),
    )


def criar_switch(master, text, variable, font_size=12, **kwargs):
    """Cria um CTkSwitch com cores Cobalt/Slate."""
    return ctk.CTkSwitch(
        master,
        text=text,
        variable=variable,
        font=font(font_size),
        text_color=THEME["text_secondary"],
        progress_color=THEME["primary"],
        button_color=THEME["text_primary"],
        button_hover_color="#E2E8F0",
        fg_color=THEME["border_strong"],
        **kwargs,
    )


def criar_botao(master, text, variant="primary", height=38, command=None, font_size=13, weight="bold", **kwargs):
    """Factory de botões padronizados com hierarquia clara e estados de hover refinados."""
    presets = {
        "primary": {
            "fg_color": THEME["primary"],
            "hover_color": THEME["primary_hover"],
            "text_color": "#FFFFFF",
            "border_width": 0,
        },
        "success": {
            "fg_color": THEME["success"],
            "hover_color": THEME["success_hover"],
            "text_color": "#FFFFFF",
            "border_width": 0,
        },
        "warning": {
            "fg_color": THEME["warning"],
            "hover_color": THEME["warning_hover"],
            "text_color": "#FFFFFF",
            "border_width": 0,
        },
        "danger": {
            "fg_color": THEME["danger"],
            "hover_color": THEME["danger_hover"],
            "text_color": "#FFFFFF",
            "border_width": 0,
        },
        "secondary": {
            "fg_color": THEME["secondary"],
            "hover_color": THEME["secondary_hover"],
            "text_color": THEME["text_primary"],
            "border_width": 1,
            "border_color": THEME["border_strong"],
        },
        "ghost": {
            "fg_color": "transparent",
            "hover_color": THEME["ghost_hover"],
            "text_color": THEME["text_secondary"],
            "border_width": 1,
            "border_color": THEME["border_subtle"],
        },
        "ghost_borderless": {
            "fg_color": "transparent",
            "hover_color": THEME["ghost_hover"],
            "text_color": THEME["text_secondary"],
            "border_width": 0,
        },
        "danger_ghost": {
            "fg_color": THEME["danger_soft"],
            "hover_color": THEME["danger_soft_hover"],
            "text_color": THEME["danger_text"],
            "border_width": 1,
            "border_color": "#4C1D24",
        },
        "warning_ghost": {
            "fg_color": THEME["warning_soft"],
            "hover_color": "#3D2B0C",
            "text_color": THEME["warning_text"],
            "border_width": 1,
            "border_color": "#4D360F",
        },
    }
    cfg = dict(presets.get(variant, presets["primary"]))
    cfg.update(kwargs)
    return ctk.CTkButton(
        master,
        text=text,
        height=height,
        corner_radius=cfg.pop("corner_radius", 10),
        font=cfg.pop("font", font(font_size, weight)),
        command=command,
        **cfg,
    )


def estilizar_modal(janela, parent, titulo, width, height, aplicar_icone_fn=None):
    """Configura um CTkToplevel com paleta escura, ícone e centralização sobre a janela pai."""
    if aplicar_icone_fn:
        aplicar_icone_fn(janela)
    janela.title(titulo)
    janela.configure(fg_color=THEME["bg_app"])
    janela.geometry(f"{width}x{height}")
    janela.attributes("-topmost", True)
    janela.after(100, lambda: janela.attributes("-topmost", False))
    try:
        janela.update_idletasks()
        x = parent.winfo_x() + (parent.winfo_width() // 2) - (width // 2)
        y = parent.winfo_y() + (parent.winfo_height() // 2) - (height // 2)
        janela.geometry(f"+{max(0, x)}+{max(0, y)}")
    except Exception:
        pass
    return janela
