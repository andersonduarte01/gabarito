"""
Seed de desenvolvimento: 8 professores + 1 turma por série + 20 alunos por turma.

Uso:
    python manage.py seed_escola
    python manage.py seed_escola --escola 2
    python manage.py seed_escola --reset
"""

import random
from datetime import date

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from faker import Faker

from apps.aluno.models import Aluno, MatriculaTurma, SituacaoMatricula
from apps.aluno.services.aluno_service import _gerar_matricula
from apps.escola.models import UnidadeEscolar
from apps.professor.services import professor_service
from apps.turma.models import Turma

fake = Faker('pt_BR')
SENHA_SEED = 'Senh@123'


class Command(BaseCommand):
    help = 'Seed: 8 professores + 1 turma por série + 20 alunos por turma'

    def add_arguments(self, parser):
        parser.add_argument(
            '--escola', type=int, default=None,
            help='ID da UnidadeEscolar (padrão: primeira cadastrada)',
        )
        parser.add_argument(
            '--reset', action='store_true',
            help='Remove TODOS os professores/alunos/turmas da escola antes de semear',
        )

    # ------------------------------------------------------------------
    # entry point
    # ------------------------------------------------------------------

    def handle(self, *args, **options):
        escola = self._get_escola(options['escola'])
        if escola is None:
            self.stderr.write(self.style.ERROR('Nenhuma escola encontrada.'))
            return

        self.stdout.write(f'\nEscola: {self.style.SUCCESS(escola.nome)}')

        ano_letivo = self._get_ano_letivo(escola)
        if ano_letivo is None:
            self.stderr.write(self.style.ERROR(
                'Nenhum Ano Letivo com status EM_ANDAMENTO encontrado.'
            ))
            return
        self.stdout.write(f'Ano letivo: {self.style.SUCCESS(str(ano_letivo.ano))}\n')

        if options['reset']:
            self._reset(escola)

        series  = self._get_series(escola)
        materias = self._get_materias(escola)

        if not series:
            self.stderr.write(self.style.ERROR('Nenhuma série ativa cadastrada.'))
            return

        professores = self._seed_professores(escola, 8)
        turmas      = self._seed_turmas(escola, ano_letivo, series)
        self._seed_alunos(escola, ano_letivo, turmas, series, 20)
        self._seed_vinculos_professor(professores, materias, turmas, ano_letivo)

        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('Seed concluído.'))

    # ------------------------------------------------------------------
    # helpers de consulta
    # ------------------------------------------------------------------

    def _get_escola(self, escola_id):
        if escola_id:
            return UnidadeEscolar.objects.filter(pk=escola_id).first()
        return UnidadeEscolar.objects.first()

    def _get_ano_letivo(self, escola):
        from django.apps import apps
        AnoLetivo = apps.get_model('ano_letivo', 'AnoLetivo')
        return (
            AnoLetivo.objects
            .filter(escola=escola, status='EM_ANDAMENTO')
            .first()
        )

    def _get_series(self, escola):
        from django.apps import apps
        Serie = apps.get_model('serie', 'Serie')
        return list(Serie.objects.filter(escola=escola, ativo=True).order_by('ordem'))

    def _get_materias(self, escola):
        from django.apps import apps
        Materia = apps.get_model('materia', 'Materia')
        return list(Materia.objects.filter(escola=escola, ativo=True).order_by('nome'))

    # ------------------------------------------------------------------
    # reset
    # ------------------------------------------------------------------

    def _reset(self, escola):
        User = get_user_model()

        aluno_ids = list(Aluno.objects.filter(escola=escola).values_list('pk', flat=True))
        uids_aluno = list(
            Aluno.objects.filter(escola=escola, usuario__isnull=False)
            .values_list('usuario_id', flat=True)
        )
        Aluno.objects.filter(escola=escola).delete()
        User.objects.filter(pk__in=uids_aluno).delete()
        self.stdout.write(self.style.WARNING(f'  {len(aluno_ids)} aluno(s) removido(s)'))

        Turma.objects.filter(escola=escola).delete()
        self.stdout.write(self.style.WARNING('  Turmas removidas'))

        from apps.core.models import VinculoEscola, PapelVinculo
        papeis_prof = PapelVinculo.objects.filter(
            vinculo__escola=escola, tipo='PROFESSOR',
        )
        uids_prof = list(
            papeis_prof.values_list('vinculo__usuario_id', flat=True)
        )
        papeis_prof.delete()
        uids_sem_papel = [
            uid for uid in uids_prof
            if not PapelVinculo.objects.filter(vinculo__usuario_id=uid).exists()
        ]
        User.objects.filter(pk__in=uids_sem_papel).delete()
        self.stdout.write(self.style.WARNING(f'  {len(uids_sem_papel)} professor(es) removido(s)'))

    # ------------------------------------------------------------------
    # professores
    # ------------------------------------------------------------------

    def _seed_professores(self, escola, quantidade):
        User = get_user_model()
        criados = []
        tentativas = 0

        while len(criados) < quantidade and tentativas < quantidade * 3:
            tentativas += 1
            nome  = fake.name()
            slug  = (
                nome.lower()
                .replace('sr. ', '').replace('sra. ', '').replace('srta. ', '')
                .replace('dr. ', '').replace('dra. ', '')
                .replace(' ', '.').replace('ã', 'a').replace('õ', 'o')
                .replace('ç', 'c').replace('á', 'a').replace('é', 'e')
                .replace('í', 'i').replace('ó', 'o').replace('ú', 'u')
                .replace('â', 'a').replace('ê', 'e').replace('ô', 'o')
                .replace('à', 'a').replace('ü', 'u').strip('.')
            )
            email = f'{slug}.seed@professor.dev'

            if User.objects.filter(email=email).exists():
                continue

            try:
                with transaction.atomic():
                    perfil = professor_service.criar(
                        escola=escola,
                        usuario_dados={'email': email, 'nome': nome, 'senha': SENHA_SEED},
                        perfil_dados={
                            'telefone': fake.cellphone_number(),
                            'tipo_vinculo': 'CLT',
                            'data_nascimento': fake.date_of_birth(minimum_age=25, maximum_age=55),
                            'data_admissao': fake.date_between(start_date='-5y', end_date='today'),
                        },
                        criado_por=None,
                    )
                criados.append(perfil)
                self.stdout.write(
                    f'  [professor] {self.style.SUCCESS(nome)} — {email}'
                )
            except ValueError as exc:
                self.stderr.write(f'  Pulando {email}: {exc}')

        self.stdout.write(f'  {len(criados)} professor(es) criado(s)\n')
        return criados

    # ------------------------------------------------------------------
    # turmas
    # ------------------------------------------------------------------

    def _seed_turmas(self, escola, ano_letivo, series):
        turmas = []
        for serie in series:
            turma, created = Turma.objects.get_or_create(
                escola=escola,
                ano_letivo=ano_letivo,
                serie=serie,
                defaults={
                    'nome': f'{serie.nome} A',
                    'turno': 'MATUTINO',
                    'capacidade': 25,
                    'ativo': True,
                },
            )
            status = self.style.SUCCESS('criada') if created else 'já existia'
            self.stdout.write(f'  [turma] {turma.nome} ({serie.nome}) — {status}')
            turmas.append(turma)

        self.stdout.write(f'  {len(turmas)} turma(s)\n')
        return turmas

    # ------------------------------------------------------------------
    # alunos
    # ------------------------------------------------------------------

    def _seed_alunos(self, escola, ano_letivo, turmas, series, por_turma):
        # Mapeamos série → ano de nascimento esperado
        # 1º Ano (ordem=1) → ~6 anos em 2026 → nascido em 2020
        ano_base = ano_letivo.ano - 6
        serie_por_id = {s.pk: s for s in series}

        total = 0
        for turma in turmas:
            ja_tem = MatriculaTurma.objects.filter(turma=turma, ano_letivo=ano_letivo).count()
            faltam = por_turma - ja_tem
            if faltam <= 0:
                self.stdout.write(f'  [turma {turma.nome}] já tem {ja_tem} alunos — pulando')
                continue

            serie = serie_por_id.get(turma.serie_id)
            ano_nasc = ano_base - (serie.ordem - 1) if serie else ano_base

            criados_turma = 0
            with transaction.atomic():
                for _ in range(faltam):
                    nome       = fake.name()
                    nascimento = date(
                        ano_nasc,
                        random.randint(1, 12),
                        random.randint(1, 28),
                    )
                    matricula = _gerar_matricula(escola)
                    aluno = Aluno.objects.create(
                        escola=escola,
                        nome_completo=nome,
                        data_nascimento=nascimento,
                        matricula=matricula,
                        ativo=True,
                    )
                    MatriculaTurma.objects.create(
                        aluno=aluno,
                        turma=turma,
                        ano_letivo=ano_letivo,
                        data_matricula=date.today(),
                        situacao=SituacaoMatricula.MATRICULADO,
                        ativo=True,
                    )
                    criados_turma += 1

            self.stdout.write(
                f'  [turma {turma.nome}] {self.style.SUCCESS(str(criados_turma))} aluno(s) criado(s)'
            )
            total += criados_turma

        self.stdout.write(f'  {total} aluno(s) no total\n')

    # ------------------------------------------------------------------
    # vínculos professor ↔ turma/matéria
    # ------------------------------------------------------------------

    def _seed_vinculos_professor(self, professores, materias, turmas, ano_letivo):
        if not professores or not materias:
            return

        for turma in turmas:
            # Um professor "titular" por turma (round-robin)
            titular = professores[turmas.index(turma) % len(professores)]
            professor_service.vincular_turma(titular, turma, ano_letivo)

            # Cada professor recebe a matéria de mesmo índice (ou ciclicamente)
            for i, materia in enumerate(materias):
                prof = professores[i % len(professores)]
                professor_service.vincular_materia_turma(prof, materia, turma, ano_letivo)

        total_links = len(turmas) * len(materias)
        self.stdout.write(f'  {total_links} vínculo(s) professor/matéria/turma criado(s)\n')
