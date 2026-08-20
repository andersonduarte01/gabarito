"""
Cron diário: verifica trials vencidos ou prestes a vencer.

Transições realizadas:
  TRIAL → TRIAL_EXPIRADO  quando hoje > data_inicio_trial + duracao_trial_dias

Alertas in-app enviados aos diretores da escola:
  D-3  aviso de 3 dias restantes
  D-1  aviso de 1 dia restante
  D-0  último dia do trial

Recomendação de agendamento:
  Linux/Mac  → crontab: 0 6 * * * python manage.py expirar_trials
  Windows    → Agendador de Tarefas, diário às 06:00
"""

from datetime import date, timedelta

from django.core.management.base import BaseCommand

from apps.planos.models import AssinaturaEscola, StatusAssinatura
from apps.planos.services import assinatura_service

_ALERTAS_DIAS = {3, 1, 0}


class Command(BaseCommand):
    help = 'Expira trials vencidos e envia alertas de proximidade aos diretores.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Simula o processamento sem gravar nada no banco.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        hoje    = date.today()

        expirados = 0
        alertas   = 0

        trials = (
            AssinaturaEscola.objects
            .filter(status=StatusAssinatura.TRIAL)
            .select_related('escola')
        )

        for ass in trials:
            if not ass.data_inicio_trial:
                continue

            prazo          = ass.data_inicio_trial + timedelta(days=ass.duracao_trial_dias)
            dias_restantes = (prazo - hoje).days

            if hoje > prazo:
                if not dry_run:
                    assinatura_service.expirar_trial(ass)
                    _notificar_diretores(ass, dias_restantes=-1)
                self.stdout.write(self.style.ERROR(
                    f'[EXPIRADO]  {ass.escola}  —  prazo era {prazo}'
                ))
                expirados += 1

            elif dias_restantes in _ALERTAS_DIAS:
                if not dry_run:
                    _notificar_diretores(ass, dias_restantes=dias_restantes)
                label = 'ÚLTIMO DIA' if dias_restantes == 0 else f'D-{dias_restantes}'
                self.stdout.write(self.style.WARNING(
                    f'[{label}]  {ass.escola}  —  expira em {prazo}'
                ))
                alertas += 1

        sufixo = '  (dry-run — nenhuma alteração gravada)' if dry_run else ''
        self.stdout.write(self.style.SUCCESS(
            f'Concluído: {expirados} expirado(s), {alertas} alerta(s) enviado(s).{sufixo}'
        ))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _notificar_diretores(assinatura: AssinaturaEscola, dias_restantes: int) -> None:
    """Cria notificação in-app para todos os diretores ativos da escola."""
    from apps.core.models import PapelVinculo
    from apps.notificacao.models import TipoNotificacao
    from apps.notificacao.services import notificacao_service

    escola = assinatura.escola

    if dias_restantes < 0:
        titulo   = 'Trial encerrado'
        mensagem = (
            f'O período de trial de {escola.nome} foi encerrado. '
            'Entre em contato para ativar sua assinatura e continuar usando o EduCare.'
        )
    elif dias_restantes == 0:
        titulo   = 'Último dia do trial'
        mensagem = (
            f'Hoje é o último dia do trial de {escola.nome}. '
            'Ative sua assinatura para não perder o acesso ao sistema.'
        )
    else:
        titulo   = f'Trial expira em {dias_restantes} dia{"s" if dias_restantes > 1 else ""}'
        mensagem = (
            f'O trial de {escola.nome} expira em {dias_restantes} '
            f'dia{"s" if dias_restantes > 1 else ""}. '
            'Acesse o painel e ative sua assinatura para garantir a continuidade do serviço.'
        )

    usuarios_diretor = (
        PapelVinculo.objects
        .filter(vinculo__escola=escola, tipo='DIRETOR', ativo=True)
        .select_related('vinculo__usuario')
        .values_list('vinculo__usuario', flat=True)
        .distinct()
    )

    from apps.core.models import Usuario
    for usuario in Usuario.objects.filter(pk__in=usuarios_diretor):
        notificacao_service.criar(
            destinatario=usuario,
            titulo=titulo,
            mensagem=mensagem,
            tipo=TipoNotificacao.SISTEMA,
        )
