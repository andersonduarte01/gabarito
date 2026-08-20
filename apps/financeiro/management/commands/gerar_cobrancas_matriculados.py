from django.core.management.base import BaseCommand, CommandError

from apps.aluno.models import MatriculaTurma
from apps.financeiro.models import CobrancaAluno, StatusCobranca, TipoCobranca
from apps.financeiro.services import financeiro_service


class Command(BaseCommand):
    help = (
        'Gera cobranças de matrícula e mensalidades para alunos matriculados '
        'que ainda não possuem cobranças no ano letivo indicado.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--ano-letivo',
            type=int,
            required=True,
            metavar='ANO',
            help='Número do ano letivo (ex: 2025)',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Simula sem salvar alterações',
        )

    def handle(self, *args, **options):
        ano     = options['ano_letivo']
        dry_run = options['dry_run']

        matriculas = (
            MatriculaTurma.objects
            .filter(ano_letivo__ano=ano, ativo=True)
            .select_related('aluno', 'turma__serie', 'turma__escola', 'ano_letivo')
            .order_by('aluno__nome_completo')
        )

        if not matriculas.exists():
            self.stdout.write(self.style.WARNING(
                f'Nenhuma matrícula ativa encontrada para o ano letivo {ano}.'
            ))
            return

        total       = matriculas.count()
        geradas     = 0
        ignoradas   = 0
        com_erro    = 0

        if dry_run:
            self.stdout.write(self.style.WARNING('Modo dry-run — nenhuma alteração será salva.'))

        self.stdout.write(f'Processando {total} matrícula(s) do ano letivo {ano}...\n')

        for mat in matriculas:
            aluno    = mat.aluno
            # verifica se já existe alguma cobrança não-cancelada de MENSALIDADE para este aluno/ano
            tem_cobranca = CobrancaAluno.objects.filter(
                aluno=aluno,
                tipo=TipoCobranca.MENSALIDADE,
                competencia__year=ano,
            ).exclude(status=StatusCobranca.CANCELADO).exists()

            if tem_cobranca:
                ignoradas += 1
                self.stdout.write(f'  IGNORADO  {aluno.nome_completo} — já possui cobranças.')
                continue

            if dry_run:
                geradas += 1
                self.stdout.write(f'  [dry-run] {aluno.nome_completo} — seria gerado.')
                continue

            try:
                financeiro_service.gerar_ao_matricular(
                    aluno=aluno,
                    turma=mat.turma,
                    ano_letivo=mat.ano_letivo,
                    criado_por=None,
                )
                geradas += 1
                self.stdout.write(f'  GERADO    {aluno.nome_completo}')
            except ValueError as exc:
                com_erro += 1
                self.stdout.write(
                    self.style.ERROR(f'  ERRO      {aluno.nome_completo} — {exc}')
                )

        self.stdout.write('')
        suffix = ' (dry-run)' if dry_run else ''
        self.stdout.write(self.style.SUCCESS(
            f'Concluído{suffix}: {geradas} gerada(s), {ignoradas} ignorada(s), {com_erro} erro(s).'
        ))
