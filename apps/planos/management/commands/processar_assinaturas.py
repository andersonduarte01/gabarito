"""
Cron diário: processa transições de assinaturas ATIVAS e em GRACE.

Nota: a expiração de trials é tratada separadamente pelo command
      `expirar_trials`, que também envia alertas D-3/D-1/D-0 aos diretores.

Recomendação de agendamento:
  Linux/Mac  → crontab: 0 6 * * * python manage.py processar_assinaturas
  Windows    → Agendador de Tarefas, diário às 06:00
"""

from datetime import date

from django.core.management.base import BaseCommand

from apps.planos.models import AssinaturaEscola, StatusAssinatura
from apps.planos.services import assinatura_service


class Command(BaseCommand):
    help = 'Processa transições de status de assinaturas ativas (ATIVA → GRACE → SUSPENSA).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Simula o processamento sem gravar nada no banco.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        hoje    = date.today()

        grace    = 0
        suspensas = 0

        # ATIVA → GRACE (data_vencimento atingida)
        for ass in AssinaturaEscola.objects.filter(
            status=StatusAssinatura.ATIVA,
            data_vencimento__lt=hoje,
        ).select_related('escola'):
            if not dry_run:
                assinatura_service.iniciar_grace(ass, usuario=None)
            self.stdout.write(self.style.WARNING(
                f'[GRACE]    {ass.escola}  —  venceu em {ass.data_vencimento}'
            ))
            grace += 1

        # GRACE → SUSPENSA (data_grace_fim atingida)
        for ass in AssinaturaEscola.objects.filter(
            status=StatusAssinatura.GRACE,
            data_grace_fim__lt=hoje,
        ).select_related('escola'):
            if not dry_run:
                assinatura_service.suspender(ass, usuario=None, observacao='Carência encerrada.')
            self.stdout.write(self.style.ERROR(
                f'[SUSPENSA] {ass.escola}'
            ))
            suspensas += 1

        sufixo = '  (dry-run — nenhuma alteração gravada)' if dry_run else ''
        self.stdout.write(self.style.SUCCESS(
            f'Concluído: {grace} em carência, {suspensas} suspensa(s).{sufixo}'
        ))
