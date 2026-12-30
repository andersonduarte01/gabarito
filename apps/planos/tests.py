"""Testes para apps/planos/services/assinatura_service.py"""
from datetime import date, timedelta

import pytest

from apps.planos.models import (
    AssinaturaEscola,
    HistoricoAssinatura,
    Modulo,
    ModuloEscola,
    StatusAssinatura,
)
from apps.planos.services import assinatura_service


# ---------------------------------------------------------------------------
# trial_valido
# ---------------------------------------------------------------------------

class TestTrialValido:
    def test_trial_dentro_do_prazo(self, assinatura_trial):
        assert assinatura_service.trial_valido(assinatura_trial) is True

    def test_trial_expirado_por_data(self, assinatura_trial_expirada):
        assert assinatura_service.trial_valido(assinatura_trial_expirada) is False

    def test_status_nao_trial_retorna_false(self, assinatura_ativa):
        assert assinatura_service.trial_valido(assinatura_ativa) is False

    def test_sem_data_inicio_retorna_false(self, escola):
        assinatura = AssinaturaEscola.objects.create(
            escola=escola,
            status=StatusAssinatura.TRIAL,
        )
        assert assinatura_service.trial_valido(assinatura) is False

    def test_trial_no_ultimo_dia_valido(self, escola):
        assinatura = AssinaturaEscola.objects.create(
            escola=escola,
            status=StatusAssinatura.TRIAL,
            data_inicio_trial=date.today() - timedelta(days=10),
            duracao_trial_dias=10,
        )
        assert assinatura_service.trial_valido(assinatura) is True


# ---------------------------------------------------------------------------
# modulo_ativo
# ---------------------------------------------------------------------------

class TestModuloAtivo:
    def test_modulo_obrigatorio_sempre_ativo(self, escola):
        # 'escola' é um CodigoModulo obrigatório — não precisa de assinatura
        assert assinatura_service.modulo_ativo(escola, 'escola') is True

    def test_sem_assinatura_modulo_opcional_inativo(self, escola):
        assert assinatura_service.modulo_ativo(escola, 'financeiro_escolar') is False

    def test_trial_valido_libera_modulo_opcional(self, escola, assinatura_trial):
        assert assinatura_service.modulo_ativo(escola, 'financeiro_escolar') is True

    def test_trial_expirado_bloqueia_modulo_opcional(self, escola, assinatura_trial_expirada):
        assert assinatura_service.modulo_ativo(escola, 'financeiro_escolar') is False

    def test_assinatura_ativa_sem_modulo_escola_retorna_false(self, escola, assinatura_ativa):
        assert assinatura_service.modulo_ativo(escola, 'financeiro_escolar') is False

    def test_assinatura_ativa_com_modulo_escola_retorna_true(self, escola, assinatura_ativa, db):
        modulo = Modulo.objects.create(codigo='financeiro_escolar', nome='Financeiro')
        assinatura_ativa.plano.modulos.add(modulo)
        ModuloEscola.objects.create(
            assinatura=assinatura_ativa, modulo=modulo, ativo=True,
        )
        assert assinatura_service.modulo_ativo(escola, 'financeiro_escolar') is True

    def test_status_suspensa_bloqueia_modulo_opcional(self, escola, plano):
        assinatura = AssinaturaEscola.objects.create(
            escola=escola,
            status=StatusAssinatura.SUSPENSA,
            plano=plano,
        )
        assert assinatura_service.modulo_ativo(escola, 'financeiro_escolar') is False


# ---------------------------------------------------------------------------
# iniciar_trial
# ---------------------------------------------------------------------------

class TestIniciarTrial:
    def test_cria_assinatura_em_trial(self, escola, db):
        assinatura = assinatura_service.iniciar_trial(escola)
        assert assinatura.status == StatusAssinatura.TRIAL
        assert assinatura.data_inicio_trial == date.today()

    def test_cria_historico(self, escola, db):
        assinatura = assinatura_service.iniciar_trial(escola)
        assert HistoricoAssinatura.objects.filter(assinatura=assinatura).count() == 1


# ---------------------------------------------------------------------------
# expirar_trial
# ---------------------------------------------------------------------------

class TestExpirarTrial:
    def test_muda_status_para_expirado(self, assinatura_trial):
        assinatura_service.expirar_trial(assinatura_trial)
        assinatura_trial.refresh_from_db()
        assert assinatura_trial.status == StatusAssinatura.TRIAL_EXPIRADO

    def test_cria_historico(self, assinatura_trial):
        assinatura_service.expirar_trial(assinatura_trial)
        log = HistoricoAssinatura.objects.get(assinatura=assinatura_trial)
        assert log.status_novo == StatusAssinatura.TRIAL_EXPIRADO


# ---------------------------------------------------------------------------
# ativar
# ---------------------------------------------------------------------------

class TestAtivar:
    def test_muda_status_para_ativa(self, assinatura_trial, plano, usuario):
        vencimento = date.today() + timedelta(days=30)
        assinatura_service.ativar(assinatura_trial, plano, vencimento, usuario)
        assinatura_trial.refresh_from_db()
        assert assinatura_trial.status == StatusAssinatura.ATIVA
        assert assinatura_trial.plano == plano
        assert assinatura_trial.data_vencimento == vencimento

    def test_cria_historico(self, assinatura_trial, plano, usuario):
        vencimento = date.today() + timedelta(days=30)
        assinatura_service.ativar(assinatura_trial, plano, vencimento, usuario)
        assert HistoricoAssinatura.objects.filter(assinatura=assinatura_trial).count() == 1


# ---------------------------------------------------------------------------
# iniciar_grace
# ---------------------------------------------------------------------------

class TestIniciarGrace:
    def test_muda_status_para_grace(self, assinatura_ativa, usuario):
        assinatura_service.iniciar_grace(assinatura_ativa, usuario)
        assinatura_ativa.refresh_from_db()
        assert assinatura_ativa.status == StatusAssinatura.GRACE
        assert assinatura_ativa.data_grace_fim == date.today() + timedelta(days=15)

    def test_cria_historico(self, assinatura_ativa, usuario):
        assinatura_service.iniciar_grace(assinatura_ativa, usuario)
        assert HistoricoAssinatura.objects.filter(assinatura=assinatura_ativa).count() == 1


# ---------------------------------------------------------------------------
# suspender / cancelar
# ---------------------------------------------------------------------------

class TestSuspender:
    def test_muda_status_para_suspensa(self, assinatura_ativa, usuario):
        assinatura_service.suspender(assinatura_ativa, usuario)
        assinatura_ativa.refresh_from_db()
        assert assinatura_ativa.status == StatusAssinatura.SUSPENSA


class TestCancelar:
    def test_muda_status_para_cancelada(self, assinatura_ativa, usuario):
        assinatura_service.cancelar(assinatura_ativa, usuario)
        assinatura_ativa.refresh_from_db()
        assert assinatura_ativa.status == StatusAssinatura.CANCELADA


# ---------------------------------------------------------------------------
# _sincronizar_modulos
# ---------------------------------------------------------------------------

class TestSincronizarModulos:
    def test_cria_modulo_escola_ao_ativar(self, assinatura_trial, plano, usuario, db):
        modulo = Modulo.objects.create(codigo='financeiro_escolar', nome='Financeiro')
        plano.modulos.add(modulo)
        vencimento = date.today() + timedelta(days=30)
        assinatura_service.ativar(assinatura_trial, plano, vencimento, usuario)
        assert ModuloEscola.objects.filter(
            assinatura=assinatura_trial, modulo=modulo, ativo=True,
        ).exists()

    def test_desativa_modulo_removido_do_plano(self, assinatura_ativa, plano, usuario, db):
        modulo = Modulo.objects.create(codigo='relatorios', nome='Relatórios')
        me = ModuloEscola.objects.create(
            assinatura=assinatura_ativa, modulo=modulo, ativo=True,
        )
        # Plano não tem este módulo — sincronizar deve desativar
        assinatura_service._sincronizar_modulos(assinatura_ativa, plano)
        me.refresh_from_db()
        assert me.ativo is False
