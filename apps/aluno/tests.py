"""Testes para apps/aluno/services/aluno_service.py"""
from datetime import date
from unittest.mock import patch

import pytest

from apps.aluno.models import Aluno, MatriculaTurma, SituacaoMatricula
from apps.aluno.services import aluno_service
from apps.planos.models import AssinaturaEscola, StatusAssinatura


# ---------------------------------------------------------------------------
# Helpers / fixtures locais
# ---------------------------------------------------------------------------

def _criar_aluno(escola, nome='João Silva'):
    """Cria um Aluno direto no banco (sem passar pelo service) para uso em fixtures."""
    from django.utils import timezone
    seq = Aluno.objects.filter(escola=escola).count() + 1
    return Aluno.objects.create(
        escola=escola,
        nome_completo=nome,
        matricula=f'{timezone.now().year}{seq:04d}',
    )


# ---------------------------------------------------------------------------
# _gerar_matricula
# ---------------------------------------------------------------------------

class TestGerarMatricula:
    def test_primeira_matricula_do_ano(self, escola):
        from django.utils import timezone
        ano = timezone.now().year
        matricula = aluno_service._gerar_matricula(escola)
        assert matricula == f'{ano}0001'

    def test_matricula_sequencial(self, escola):
        from django.utils import timezone
        _criar_aluno(escola)
        ano = timezone.now().year
        matricula = aluno_service._gerar_matricula(escola)
        assert matricula == f'{ano}0002'

    def test_escolas_diferentes_tem_sequencias_independentes(self, escola, db):
        from apps.escola.models import UnidadeEscolar
        from django.utils import timezone
        escola_b = UnidadeEscolar.objects.create(nome='Escola B')
        _criar_aluno(escola)
        _criar_aluno(escola)
        ano = timezone.now().year
        # Escola B ainda não tem alunos — deve iniciar em 0001
        assert aluno_service._gerar_matricula(escola_b) == f'{ano}0001'


# ---------------------------------------------------------------------------
# limite trial
# ---------------------------------------------------------------------------

class TestLimiteTrial:
    def test_sem_assinatura_nao_lanca_erro(self, escola):
        # Sem assinatura nem trial, criar não deve bloquear por limite
        aluno_service._verificar_limite_trial(escola)  # não levanta

    def test_trial_abaixo_do_limite_permite_criar(self, escola, assinatura_trial):
        # limite = 5, nenhum aluno ainda
        aluno_service._verificar_limite_trial(escola)  # não levanta

    def test_trial_no_limite_bloqueia(self, escola, assinatura_trial):
        for i in range(5):
            _criar_aluno(escola, nome=f'Aluno {i}')
        with pytest.raises(ValueError, match='Limite do trial'):
            aluno_service._verificar_limite_trial(escola)

    def test_assinatura_ativa_nao_bloqueia_apos_limite(self, escola, assinatura_ativa):
        for i in range(10):
            _criar_aluno(escola, nome=f'Aluno {i}')
        # Com assinatura ativa, limite não se aplica
        aluno_service._verificar_limite_trial(escola)  # não levanta


# ---------------------------------------------------------------------------
# criar
# ---------------------------------------------------------------------------

class TestCriarAluno:
    def test_cria_aluno_e_gera_matricula(self, escola, db):
        from django.utils import timezone
        with patch('apps.financeiro.services.financeiro_service.gerar_ao_matricular'):
            aluno = aluno_service.criar(escola, {'nome_completo': 'Maria Santos'})
        assert aluno.pk is not None
        assert aluno.matricula.startswith(str(timezone.now().year))
        assert aluno.escola == escola

    def test_cria_com_turma_cria_matricula_turma(self, escola, turma, ano_letivo, db):
        """Quando turma e ano_letivo são passados, MatriculaTurma deve ser criada."""
        with patch('apps.financeiro.services.financeiro_service.gerar_ao_matricular'):
            aluno = aluno_service.criar(escola, {
                'nome_completo': 'Carlos Lima',
                'turma': turma,
                'ano_letivo': ano_letivo,
            })
        assert MatriculaTurma.objects.filter(aluno=aluno, turma=turma).exists()


# ---------------------------------------------------------------------------
# editar
# ---------------------------------------------------------------------------

class TestEditarAluno:
    def test_edita_nome(self, escola):
        aluno = _criar_aluno(escola)
        aluno_service.editar(aluno, {'nome_completo': 'João Editado'})
        aluno.refresh_from_db()
        assert aluno.nome_completo == 'João Editado'


# ---------------------------------------------------------------------------
# desativar / reativar
# ---------------------------------------------------------------------------

class TestDesativarReativar:
    def test_desativar_marca_inativo(self, escola):
        aluno = _criar_aluno(escola)
        aluno_service.desativar(aluno)
        aluno.refresh_from_db()
        assert aluno.ativo is False

    def test_reativar_marca_ativo(self, escola):
        aluno = _criar_aluno(escola)
        aluno.ativo = False
        aluno.save()
        aluno_service.reativar(aluno)
        aluno.refresh_from_db()
        assert aluno.ativo is True

    def test_desativar_desativa_vinculos_responsavel(self, escola, db):
        from unittest.mock import patch as p
        aluno = _criar_aluno(escola)
        with p('apps.responsavel.models.VinculoResponsavelAluno.objects') as mock_qs:
            mock_qs.filter.return_value.update.return_value = 0
            aluno_service.desativar(aluno)
            mock_qs.filter.assert_called_once_with(aluno=aluno)


# ---------------------------------------------------------------------------
# matricular
# ---------------------------------------------------------------------------

class TestMatricular:
    def test_rejeita_segunda_matricula_ativa_no_mesmo_ano(self, escola, turma, ano_letivo, db):
        aluno = _criar_aluno(escola)
        MatriculaTurma.objects.create(
            aluno=aluno,
            turma=turma,
            ano_letivo=ano_letivo,
        )
        with pytest.raises(ValueError, match='já possui matrícula ativa'):
            with patch('apps.financeiro.services.financeiro_service.gerar_ao_matricular'):
                aluno_service.matricular(aluno, turma, ano_letivo)


# ---------------------------------------------------------------------------
# _encerrar_matricula (via transferir / evadir / concluir)
# ---------------------------------------------------------------------------

class TestEncerrarMatricula:
    def _setup_matricula(self, escola, turma, ano_letivo):
        aluno = _criar_aluno(escola)
        mt = MatriculaTurma.objects.create(
            aluno=aluno,
            turma=turma,
            ano_letivo=ano_letivo,
        )
        return aluno, mt

    def test_transferir_desativa_matricula_e_aluno(self, escola, turma, ano_letivo, db):
        aluno, mt = self._setup_matricula(escola, turma, ano_letivo)
        with patch('apps.financeiro.services.financeiro_service.cancelar_previstas_aluno'):
            aluno_service.transferir(mt)
        mt.refresh_from_db()
        aluno.refresh_from_db()
        assert mt.situacao == SituacaoMatricula.TRANSFERIDO
        assert mt.ativo is False
        assert aluno.ativo is False

    def test_concluir_desativa_matricula_mas_mantem_aluno_ativo(self, escola, turma, ano_letivo, db):
        aluno, mt = self._setup_matricula(escola, turma, ano_letivo)
        with patch('apps.financeiro.services.financeiro_service.cancelar_previstas_aluno'):
            aluno_service.concluir(mt)
        mt.refresh_from_db()
        aluno.refresh_from_db()
        assert mt.situacao == SituacaoMatricula.CONCLUINTE
        assert mt.ativo is False
        # Concluinte não desativa o aluno
        assert aluno.ativo is True

    def test_evadir_desativa_matricula_e_aluno(self, escola, turma, ano_letivo, db):
        aluno, mt = self._setup_matricula(escola, turma, ano_letivo)
        with patch('apps.financeiro.services.financeiro_service.cancelar_previstas_aluno'):
            aluno_service.evadir(mt)
        mt.refresh_from_db()
        aluno.refresh_from_db()
        assert mt.situacao == SituacaoMatricula.EVADIDO
        assert aluno.ativo is False
