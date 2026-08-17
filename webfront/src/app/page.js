"use client";

import { useState, useEffect } from "react";

// ============================================
// ICONS SVG
// ============================================
function ChevronDown({ className }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M6 9l6 6 6-6" />
    </svg>
  );
}

function DownloadIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>;
}

function LinkIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>;
}

function GamepadIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="2" y="6" width="20" height="12" rx="2" ry="2"/><line x1="6" y1="12" x2="10" y2="12"/><line x1="8" y1="10" x2="8" y2="14"/><line x1="15" y1="13" x2="15.01" y2="13"/><line x1="18" y1="11" x2="18.01" y2="11"/></svg>;
}

function LockIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>;
}

function CloudIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/></svg>;
}

function RefreshIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 2v6h-6"/><path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M3 22v-6h6"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/></svg>;
}

function GlobeIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>;
}

function DollarSignIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg>;
}

function MonitorIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="2" y="3" width="20" height="14" rx="2" ry="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>;
}

function RocketIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z"/><path d="m12 15-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z"/><path d="M9 12H4s.55-3.03 2-4c1.62-1.08 5 0 5 0"/><path d="M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5"/></svg>;
}

function ToolIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/></svg>;
}

function TargetIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/></svg>;
}

function SettingsIcon({ className }) {
  return <svg className={className} width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>;
}

// ============================================
// NAVBAR
// ============================================
function Navbar() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => {
    const handleScroll = () => setScrolled(window.scrollY > 20);
    window.addEventListener("scroll", handleScroll);
    return () => window.removeEventListener("scroll", handleScroll);
  }, []);

  const handleNavClick = () => setMobileOpen(false);

  return (
    <nav className="navbar" style={scrolled ? { boxShadow: "0 4px 30px rgba(0,0,0,0.3)" } : {}}>
      <div className="navbar-inner">
        <a href="#home" className="navbar-logo">
          <img src="/relay_ico.png" alt="Relay" />
          <span>Relay</span>
        </a>

        <button
          className="navbar-hamburger"
          onClick={() => setMobileOpen(!mobileOpen)}
          aria-label="Menu"
        >
          <span></span>
          <span></span>
          <span></span>
        </button>

        <ul className={`navbar-links ${mobileOpen ? "open" : ""}`}>
          <li><a href="#home" onClick={handleNavClick}>Home</a></li>
          <li><a href="#como-funciona" onClick={handleNavClick}>Como Funciona</a></li>
          <li><a href="#download" onClick={handleNavClick}>Download</a></li>
          <li><a href="#tutorial" onClick={handleNavClick}>Tutorial</a></li>
        </ul>
      </div>
    </nav>
  );
}

// ============================================
// HERO
// ============================================
function Hero() {
  return (
    <section className="hero" id="home">
      <div className="hero-bg">
        <div className="hero-grid"></div>
        <div className="hero-particles">
          <div className="particle"></div>
          <div className="particle"></div>
          <div className="particle"></div>
          <div className="particle"></div>
          <div className="particle"></div>
          <div className="particle"></div>
        </div>
      </div>

      <div className="hero-content">


        <h1>
          Um servidor de Minecraft{" "}
          <br />
          <span className="highlight">que ninguém paga.</span>
        </h1>

        <p className="hero-description">
          O Relay deixa você e seus amigos se revezarem como host.
          Quando um sai, o próximo assume — e o mundo continua de onde parou.
        </p>

        <div className="hero-actions">
          <a href="#download" className="btn btn-primary">
            ⬇ Baixar
          </a>
          <a href="#como-funciona" className="btn btn-secondary">
            Como funciona? →
          </a>
        </div>
      </div>
    </section>
  );
}

// ============================================
// STEPS (Como Funciona)
// ============================================
function Steps() {
  const steps = [
    {
      icon: <DownloadIcon className="step-icon" />,
      title: "Instale",
      description: "Baixa o instalador e roda. Ele já traz tudo junto — VPN, sincronização, motor de jogo.",
    },
    {
      icon: <LinkIcon className="step-icon" />,
      title: "Conecte",
      description: "Cria um servidor ou entra num que já existe com um código de 6 dígitos que seu amigo te manda.",
    },
    {
      icon: <GamepadIcon className="step-icon" />,
      title: "Jogue",
      description: "Quando é a sua vez, o Relay baixa o mundo, liga tudo e inicia o servidor pra você. Fechou o jogo? Ele salva na nuvem pro próximo.",
    },
  ];

  return (
    <section className="steps" id="como-funciona">
      <div className="container">
        <div className="steps-header">
          <h2 className="section-title">Como funciona?</h2>
          <p className="section-subtitle" style={{ margin: "0 auto" }}>
            Três passos. Sem terminal, sem configuração manual.
          </p>
        </div>

        <div className="steps-grid">
          {steps.map((step, i) => (
            <div key={i} className="step-card">
              {step.icon}
              <div className="step-number">{i + 1}</div>
              <h3>{step.title}</h3>
              <p>{step.description}</p>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

// ============================================
// FEATURES
// ============================================
function Features() {
  const features = [
    {
      icon: <LockIcon className="feature-icon" />,
      title: "VPN entre amigos",
      description: "Todo mundo se conecta por uma rede privada (Tailscale). Sem abrir portas, sem dor de cabeça.",
    },
    {
      icon: <CloudIcon className="feature-icon" />,
      title: "Mundo na nuvem",
      description: "O mapa do servidor fica salvo no Google Drive. Se seu PC pegar fogo, o mundo sobrevive.",
    },
    {
      icon: <RefreshIcon className="feature-icon" />,
      title: "Fila automática",
      description: "Tem gente jogando? Você entra na fila. Quando o host sair, o próximo assume sozinho.",
    },
    {
      icon: <GlobeIcon className="feature-icon" />,
      title: "Endereço fixo",
      description: "DNS dinâmico via DuckDNS. Seus amigos conectam sempre no mesmo endereço, não importa quem está hostando.",
    },
    {
      icon: <DollarSignIcon className="feature-icon" />,
      title: "Custo: zero",
      description: "Roda no PC de quem está jogando. Sem mensalidade, sem servidor alugado.",
    },
    {
      icon: <MonitorIcon className="feature-icon" />,
      title: "Tudo visual",
      description: "Criar servidor, entrar na fila, gerenciar membros — tudo pela interface. Nada de terminal.",
    },
  ];

  return (
    <section id="features">
      <div className="container">
        <div className="features-header">
          <h2 className="section-title">O que vem junto</h2>
          <p className="section-subtitle" style={{ margin: "0 auto" }}>
            O instalador já traz tudo que precisa pra funcionar.
          </p>
        </div>

        <div className="features-grid">
          {features.map((f, i) => (
            <div key={i} className="feature-card">
              {f.icon}
              <h3>{f.title}</h3>
              <p>{f.description}</p>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

// ============================================
// DOWNLOAD
// ============================================
function Download() {
  return (
    <section className="download" id="download">
      <div className="container">
        <div className="download-wrapper">
          <div className="download-glow"></div>

          <div>
            <h2 className="section-title">Download</h2>
            <p className="section-subtitle" style={{ margin: "0 auto" }}>
              Baixa, instala, e em poucos minutos já dá pra jogar.
            </p>
          </div>

          <div className="download-card">
            <span className="download-version">● v1.0</span>
            <h3>Relay Installer</h3>
            <p className="download-desc">Windows • ~700 MB (inclui 3 motores de servidor)</p>

            <a
              href="https://github.com/Zeus-Alvs/Relay/releases/download/installer/Relay_Installer.exe"
              className="btn btn-download"
            >
              ⬇ Baixar para Windows
            </a>

            <div className="download-reqs">
              <span className="download-req">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M9 12l2 2 4-4" /><circle cx="12" cy="12" r="10" /></svg>
                Windows 10+
              </span>
              <span className="download-req">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M9 12l2 2 4-4" /><circle cx="12" cy="12" r="10" /></svg>
                4 GB RAM
              </span>
              <span className="download-req">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M9 12l2 2 4-4" /><circle cx="12" cy="12" r="10" /></svg>
                Internet
              </span>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}


// ============================================
// TUTORIAL
// ============================================
function Tutorial() {
  const [openIndex, setOpenIndex] = useState(null);

  const toggle = (index) => {
    setOpenIndex(openIndex === index ? null : index);
  };

  const sections = [
    {
      icon: <RocketIcon className="accordion-trigger-icon" />,
      title: "Início Rápido",
      content: (
        <>
          <p>
            Depois de instalar, abre o Relay e cria tua conta. Daí você pode
            criar um servidor novo ou entrar num existente usando um código de
            6 dígitos que alguém te passe.
          </p>
          <p>
            Pra jogar, é só clicar em <strong>"Entrar no Relay"</strong> no
            dashboard do servidor. Se ninguém tiver jogando, você vira host
            na hora. Se alguém já estiver, você entra na fila e espera a vez.
          </p>
        </>
      ),
    },
    {
      icon: <ToolIcon className="accordion-trigger-icon" />,
      title: "Criando um Servidor",
      content: (
        <>
          <p>
            Criar um servidor precisa de algumas coisas extras. Parece chato,
            mas cada uma leva poucos minutos:
          </p>
          <p>
            <strong>1. Tailscale Auth Key</strong> — A VPN que conecta todo mundo.<br />
            <strong>2. DuckDNS</strong> — Pra ter um endereço fixo (opcional, mas recomendado).<br />
            <strong>3. Token do Google Drive</strong> — Pra salvar o mundo na nuvem.<br />
            <strong>4. Preparando o Servidor</strong> — O arquivo <code>server.jar</code> do seu modpack ou versão do Minecraft.
          </p>
        </>
      ),
    },
    {
      icon: <TargetIcon className="accordion-trigger-icon" />,
      title: "Entrando num Servidor",
      content: (
        <>
          <p>
            Alguém te mandou um código de 6 dígitos? Vai em{" "}
            <strong>"Entrar com Código"</strong> no hub, cola o código e confirma.
            O servidor aparece na tua lista na hora.
          </p>
          <p>
            Depois é só clicar no servidor e apertar{" "}
            <strong>"Entrar no Relay"</strong> pra jogar ou entrar na fila.
          </p>
        </>
      ),
    },
    {
      icon: <SettingsIcon className="accordion-trigger-icon" />,
      title: "Configurações Avançadas",
      content: (
        <>
          <p>Se você for admin do servidor, tem umas opções extras:</p>
          <p>
            • <strong>Upload de Mods/Plugins</strong> — Manda mods pro servidor
              e todo mundo recebe automaticamente.<br />
            • <strong>server.properties</strong> — Edita as configs do servidor
              pela interface.<br />
            • <strong>Gestão de Membros</strong> — Promove admin, expulsa gente,
              etc.<br />
            • <strong>Forçar Destravamento</strong> — Se travou na nuvem, reseta
              o estado.
          </p>
        </>
      ),
    },
  ];

  return (
    <section id="tutorial">
      <div className="container">
        <div className="tutorial-header">
          <h2 className="section-title">Tutorial</h2>
          <p className="section-subtitle" style={{ margin: "0 auto" }}>
            Do download ao primeiro jogo — tudo que você precisa saber.
          </p>
        </div>

        <div className="accordion">
          {sections.map((section, i) => (
            <div
              key={i}
              className={`accordion-item ${openIndex === i ? "open" : ""}`}
            >
              <button className="accordion-trigger" onClick={() => toggle(i)}>
                <span className="accordion-trigger-left">
                  {section.icon}
                  {section.title}
                </span>
                <ChevronDown className="accordion-chevron" />
              </button>
              <div className="accordion-content">
                <div className="accordion-body"><div className="accordion-body-inner">{section.content}</div></div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

// ============================================
// FOOTER
// ============================================
function Footer() {
  const year = new Date().getFullYear();

  return (
    <footer className="footer">
      <div className="container">
        <div className="footer-inner">
          <div className="footer-brand">
            <img src="/relay_ico.png" alt="" />
            Relay
          </div>

          <p className="footer-copy">© {year} Relay</p>

          <ul className="footer-links">
            <li><a href="#home">Home</a></li>
            <li><a href="#download">Download</a></li>
            <li><a href="#tutorial">Tutorial</a></li>
          </ul>
        </div>
      </div>
    </footer>
  );
}

// ============================================
// PAGE
// ============================================
export default function Home() {
  return (
    <>
      <Navbar />
      <main>
        <Hero />
        <Steps />
        <Features />
        <Download />
        <Tutorial />
      </main>
      <Footer />
    </>
  );
}
