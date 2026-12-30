"""Fixtures compartilhadas entre todos os apps."""
from datetime import date, timedelta

import pytest

from apps.ano_letivo.models import AnoLetivo, StatusAnoLetivo
from apps.core.models import Usuario
from apps.escola.models import SegmentoEscolar, TipoSegmento, UnidadeEscolar
from apps.planos.models import AssinaturaEscola, Plano, StatusAssinatura
from apps.serie.models import Serie
from apps.turma.models import Turma, Turno


@pytest.fixture
def escola(db):
    return UnidadeEscolar.objects.create(nome='Escola Teste')


@pytest.fixture
def usuario(db):
    return Usuario.objects.create_user(
        email='admin@teste.com',
        nome='Admin Teste',
        password='senha123',
    )


@pytest.fixture
def plano(db):
    return Plano.objects.create(
        nome='Plano Básico',
        preco_mensal='199.00',
    )


@pytest.fixture
def assinatura_trial(escola):
    return AssinaturaEscola.objects.create(
        escola=escola,
        status=StatusAssinatura.TRIAL,
        data_inicio_trial=date.today(),
        duracao_trial_dias=10,
        limite_alunos_trial=5,
    )


@pytest.fixture
def assinatura_trial_expirada(escola):
    return AssinaturaEscola.objects.create(
        escola=escola,
        status=StatusAssinatura.TRIAL,
        data_inicio_trial=date.today() - timedelta(days=20),
        duracao_trial_dias=10,
        limite_alunos_trial=5,
    )


@pytest.fixture
def assinatura_ativa(escola, plano):
    return AssinaturaEscola.objects.create(
        escola=escola,
        status=StatusAssinatura.ATIVA,
        plano=plano,
        data_inicio=date.today(),
        data_vencimento=date.today() + timedelta(days=30),
    )


@pytest.fixture
def ano_letivo(escola, usuario):
    return AnoLetivo.objects.create(
        escola=escola,
        ano=2026,
        data_inicio=date(2026, 2, 1),
        data_fim=date(2026, 12, 15),
        status=StatusAnoLetivo.EM_ANDAMENTO,
        criado_por=usuario,
    )


@pytest.fixture
def segmento(escola):
    return SegmentoEscolar.objects.create(escola=escola, tipo=TipoSegmento.FI)


@pytest.fixture
def serie(escola, segmento):
    return Serie.objects.create(
        escola=escola, segmento=segmento, nome='5º Ano', ordem=5,
    )


@pytest.fixture
def turma(escola, ano_letivo, serie):
    return Turma.objects.create(
        escola=escola,
        ano_letivo=ano_letivo,
        serie=serie,
        nome='A',
        turno=Turno.MATUTINO,
    )
