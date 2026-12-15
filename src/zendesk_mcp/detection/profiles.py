"""Perfis mantidos no código e selecionados pelo nome versionado."""

from hashlib import sha256
from types import MappingProxyType

from .engine import Profile, Rule

_VOCABULARY = {
    "login": "login entrar autenticacao acesso logar signin",
    "passwd": "senha password",
    "reset": "recuperar recuperacao redefinir reset esqueci esquecida",
    "admin": "cadastro cadastrar permissao perfil solicitacao administrativo",
    "report": "relatorio relatorios exportacao exportar",
    "ticket": "ticket tickets chamado chamados abertura",
    "api": "api integracao webhook",
    "pay": "pagamento boletos boleto cobranca",
    "sync": "sincronizacao sincronizar",
    "upload": "anexo anexos upload arquivo",
    "err": "erro error err0 falha falhou falhando falhas exception",
    "slow": "lento lenta lentidao demorando demora timeout",
    "offline": "indisponivel indisponibilidade caiu offline",
    "reject": "negado recusado bloqueado",
    "blank": "branco vazia vazio",
}

_ARGOS = Profile(
    version="argos-v1",
    aliases=MappingProxyType({
        alias: token for token, aliases in _VOCABULARY.items() for alias in aliases.split()
    }),
    components=("login", "report", "ticket", "api", "pay", "sync", "upload"),
    symptoms=("err", "slow", "offline", "reject", "blank"),
    rules=(
        Rule("password_reset_error", (frozenset({"passwd"}), frozenset({"reset"}), frozenset({"err"}))),
        Rule("password_recovery", (frozenset({"passwd"}), frozenset({"reset"})), routine=True,
             excluded=frozenset({"offline", "reject", "slow", "blank"})),
        Rule("administrative_request", (frozenset({"admin"}), frozenset({"login", "passwd"})), routine=True,
             excluded=frozenset({"err", "offline", "reject", "slow", "blank"})),
        Rule("login_denied", (frozenset({"login"}), frozenset({"reject"}))),
        Rule("login_error", (frozenset({"login"}), frozenset({"err"}))),
        Rule("ticket_opening_error", (frozenset({"ticket"}), frozenset({"err"}))),
    ),
)

PROFILES = MappingProxyType({_ARGOS.version: _ARGOS})


def profile_identity(profile: Profile) -> str:
    rules = tuple(
        (rule.name, tuple(tuple(sorted(group)) for group in rule.required), rule.routine, tuple(sorted(rule.excluded)))
        for rule in profile.rules
    )
    values = (
        profile.version, tuple(sorted(profile.aliases.items())), profile.components, profile.symptoms, rules,
        profile.min_incident_tickets, profile.min_incident_orgs, profile.burst_seconds,
        profile.min_baseline_tickets, profile.min_growth_tickets, profile.min_growth_ratio,
    )
    return f"{profile.version}:{sha256(repr(values).encode()).hexdigest()}"
