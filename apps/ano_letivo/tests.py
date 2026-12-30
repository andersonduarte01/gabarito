"""Testes para apps/ano_letivo/services/ano_letivo_service.py"""
from datetime import date

import pytest

from apps.ano_letivo.models import AnoLetivo, PeriodoLetivo, StatusAnoLetivo
from apps.ano_letivo.services.ano_letivo_service import (
    AnoLetivoError,
    criar,
    criar_periodo,
    editar_periodo,
    encerrar,
    iniciar,
    remover_periodo,
)


# ---------------------------------------------------------------------------
# Fixture local: ano_letivo em planejamento
# ---------------------------------------------------------------------------

@pytest.fixture
def ano_base(escola, usuario):
    return criar(escola, {
        'ano': 2026,
        'data_inicio': date(2026, 2, 1),
        'data_fim': date(2026, 12, 15),
    }, criado_por=usuario)


@pytest.fixture
def periodo_1(ano_base):
    return criar_periodo(ano_base, {
        'numero': 1,
        'nome': '1º Bimestre',
        'data_inicio': date(2026, 2, 1),
        'data_fim': date(2026, 4, 30),
    })


# ---------------------------------------------------------------------------
# criar
# ---------------------------------------------------------------------------

class TestCriar:
    def test_cria_em_planejamento(self, escola, usuario):
        ano = criar(escola, {
            'ano': 2026,
            'data_inicio': date(2026, 2, 1),
            'data_fim': date(2026, 12, 15),
        }, criado_por=usuario)
        assert ano.status == StatusAnoLetivo.EM_PLANEJAMENTO

    def test_rejeita_ano_duplicado(self, escola, usuario, ano_base):
        with pytest.raises(AnoLetivoError, match='Já existe'):
            criar(escola, {
                'ano': 2026,
                'data_inicio': date(2026, 3, 1),
                'data_fim': date(2026, 11, 30),
            }, criado_por=usuario)

    def test_rejeita_data_inicio_maior_que_fim(self, escola, usuario):
        with pytest.raises(AnoLetivoError, match='anterior'):
            criar(escola, {
                'ano': 2027,
                'data_inicio': date(2027, 12, 1),
                'data_fim': date(2027, 2, 1),
            }, criado_por=usuario)

    def test_anos_diferentes_na_mesma_escola_permitidos(self, escola, usuario, ano_base):
        ano2 = criar(escola, {
            'ano': 2027,
            'data_inicio': date(2027, 2, 1),
            'data_fim': date(2027, 12, 15),
        }, criado_por=usuario)
        assert ano2.pk != ano_base.pk


# ---------------------------------------------------------------------------
# iniciar
# ---------------------------------------------------------------------------

class TestIniciar:
    def test_muda_status_para_em_andamento(self, ano_base, usuario):
        iniciar(ano_base, usuario)
        ano_base.refresh_from_db()
        assert ano_base.status == StatusAnoLetivo.EM_ANDAMENTO

    def test_rejeita_se_ja_encerrado(self, ano_base, usuario):
        iniciar(ano_base, usuario)
        encerrar(ano_base, usuario)
        with pytest.raises(AnoLetivoError, match='planejamento'):
            iniciar(ano_base, usuario)

    def test_rejeita_segundo_ano_em_andamento_na_mesma_escola(self, escola, usuario, ano_base):
        iniciar(ano_base, usuario)
        ano2 = criar(escola, {
            'ano': 2027,
            'data_inicio': date(2027, 2, 1),
            'data_fim': date(2027, 12, 15),
        }, criado_por=usuario)
        with pytest.raises(AnoLetivoError, match='andamento'):
            iniciar(ano2, usuario)

    def test_escolas_diferentes_podem_ter_ano_em_andamento_simultaneamente(self, usuario, db):
        from apps.escola.models import UnidadeEscolar
        escola_a = UnidadeEscolar.objects.create(nome='Escola A')
        escola_b = UnidadeEscolar.objects.create(nome='Escola B')
        ano_a = criar(escola_a, {'ano': 2026, 'data_inicio': date(2026, 2, 1), 'data_fim': date(2026, 12, 15)}, criado_por=usuario)
        ano_b = criar(escola_b, {'ano': 2026, 'data_inicio': date(2026, 2, 1), 'data_fim': date(2026, 12, 15)}, criado_por=usuario)
        iniciar(ano_a, usuario)
        iniciar(ano_b, usuario)  # não deve levantar erro
        ano_a.refresh_from_db()
        ano_b.refresh_from_db()
        assert ano_a.status == StatusAnoLetivo.EM_ANDAMENTO
        assert ano_b.status == StatusAnoLetivo.EM_ANDAMENTO


# ---------------------------------------------------------------------------
# encerrar
# ---------------------------------------------------------------------------

class TestEncerrar:
    def test_muda_status_para_encerrado(self, ano_base, usuario):
        iniciar(ano_base, usuario)
        encerrar(ano_base, usuario)
        ano_base.refresh_from_db()
        assert ano_base.status == StatusAnoLetivo.ENCERRADO

    def test_rejeita_encerrar_se_em_planejamento(self, ano_base, usuario):
        with pytest.raises(AnoLetivoError, match='andamento'):
            encerrar(ano_base, usuario)


# ---------------------------------------------------------------------------
# criar_periodo
# ---------------------------------------------------------------------------

class TestCriarPeriodo:
    def test_cria_periodo_dentro_do_ano(self, ano_base):
        periodo = criar_periodo(ano_base, {
            'numero': 1,
            'nome': '1º Bimestre',
            'data_inicio': date(2026, 2, 1),
            'data_fim': date(2026, 4, 30),
        })
        assert periodo.pk is not None
        assert PeriodoLetivo.objects.filter(ano_letivo=ano_base).count() == 1

    def test_rejeita_periodo_fora_do_intervalo_do_ano(self, ano_base):
        with pytest.raises(AnoLetivoError, match='dentro do ano letivo'):
            criar_periodo(ano_base, {
                'numero': 1,
                'nome': 'Fora',
                'data_inicio': date(2025, 12, 1),
                'data_fim': date(2026, 3, 31),
            })

    def test_rejeita_sobreposicao_de_periodos(self, ano_base, periodo_1):
        with pytest.raises(AnoLetivoError, match='sobrepõem'):
            criar_periodo(ano_base, {
                'numero': 2,
                'nome': '2º Bimestre',
                'data_inicio': date(2026, 4, 1),  # sobrepõe com periodo_1 (até 30/04)
                'data_fim': date(2026, 6, 30),
            })

    def test_aceita_periodo_consecutivo_sem_sobreposicao(self, ano_base, periodo_1):
        p2 = criar_periodo(ano_base, {
            'numero': 2,
            'nome': '2º Bimestre',
            'data_inicio': date(2026, 5, 1),  # começa após fim do periodo_1
            'data_fim': date(2026, 6, 30),
        })
        assert p2.pk is not None

    def test_rejeita_periodo_em_ano_encerrado(self, ano_base, usuario):
        iniciar(ano_base, usuario)
        encerrar(ano_base, usuario)
        with pytest.raises(AnoLetivoError, match='encerrado'):
            criar_periodo(ano_base, {
                'numero': 1,
                'nome': 'Tardio',
                'data_inicio': date(2026, 3, 1),
                'data_fim': date(2026, 4, 30),
            })


# ---------------------------------------------------------------------------
# editar_periodo
# ---------------------------------------------------------------------------

class TestEditarPeriodo:
    def test_edita_nome_e_datas(self, ano_base, periodo_1):
        editar_periodo(periodo_1, {
            'numero': 1,
            'nome': '1º Bimestre Editado',
            'data_inicio': date(2026, 2, 1),
            'data_fim': date(2026, 5, 15),
        })
        periodo_1.refresh_from_db()
        assert periodo_1.nome == '1º Bimestre Editado'
        assert periodo_1.data_fim == date(2026, 5, 15)

    def test_rejeita_edicao_que_causa_sobreposicao(self, ano_base, periodo_1):
        periodo_2 = criar_periodo(ano_base, {
            'numero': 2,
            'nome': '2º Bimestre',
            'data_inicio': date(2026, 5, 1),
            'data_fim': date(2026, 6, 30),
        })
        with pytest.raises(AnoLetivoError, match='sobrepõem'):
            editar_periodo(periodo_1, {
                'numero': 1,
                'nome': '1º Bimestre',
                'data_inicio': date(2026, 2, 1),
                'data_fim': date(2026, 5, 15),  # sobrepõe o periodo_2
            })


# ---------------------------------------------------------------------------
# remover_periodo
# ---------------------------------------------------------------------------

class TestRemoverPeriodo:
    def test_remove_periodo(self, ano_base, periodo_1):
        pk = periodo_1.pk
        remover_periodo(periodo_1)
        assert not PeriodoLetivo.objects.filter(pk=pk).exists()

    def test_rejeita_remocao_em_ano_encerrado(self, ano_base, periodo_1, usuario):
        iniciar(ano_base, usuario)
        encerrar(ano_base, usuario)
        with pytest.raises(AnoLetivoError, match='encerrado'):
            remover_periodo(periodo_1)
