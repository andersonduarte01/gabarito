from django.core.management.base import BaseCommand

from apps.financeiro.services import financeiro_service


class Command(BaseCommand):
    help = 'Transiciona cobranças PREVISTA → PENDENTE quando dentro do prazo de antecedência'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Simula sem salvar alterações',
        )

    def handle(self, *args, **options):
        if options['dry_run']:
            self.stdout.write('Modo dry-run — nenhuma alteração será salva.')
            return
        total = financeiro_service.ativar_cobrancas()
        self.stdout.write(self.style.SUCCESS(f'{total} cobrança(s) PREVISTA → PENDENTE'))