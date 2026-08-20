from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline

from .models import (
    AssinaturaRecorrente,
    CobrancaAluno,
    RegistroPagamento,
    Renegociacao,
    TabelaMensalidade,
)


class RegistroPagamentoInline(TabularInline):
    model  = RegistroPagamento
    extra  = 0
    fields = ('valor_pago', 'pago_em', 'forma_pagamento', 'registrado_por')
    readonly_fields = ('registrado_por',)


@admin.register(TabelaMensalidade)
class TabelaMensalidadeAdmin(ModelAdmin):
    list_display  = ('escola', 'serie', 'valor_matricula', 'valor_mensalidade', 'ativo')
    list_filter   = ('ativo',)
    search_fields = ('escola__nome', 'serie__nome')


@admin.register(CobrancaAluno)
class CobrancaAlunoAdmin(ModelAdmin):
    list_display    = ('aluno', 'tipo', 'descricao', 'competencia', 'valor_final', 'vencimento', 'status', 'gateway')
    list_filter     = ('status', 'tipo', 'gateway')
    search_fields   = ('aluno__nome_completo', 'descricao', 'gateway_id')
    readonly_fields = ('criado_em', 'criado_por', 'valor_final')
    date_hierarchy  = 'vencimento'
    inlines         = [RegistroPagamentoInline]


@admin.register(RegistroPagamento)
class RegistroPagamentoAdmin(ModelAdmin):
    list_display  = ('cobranca', 'valor_pago', 'forma_pagamento', 'pago_em', 'registrado_por')
    list_filter   = ('forma_pagamento',)
    readonly_fields = ('criado_em',)


@admin.register(Renegociacao)
class RenegociacaoAdmin(ModelAdmin):
    list_display    = ('pk', 'responsavel', 'valor_original', 'valor_negociado', 'desconto_concedido', 'aprovado_por', 'criado_em')
    readonly_fields = ('criado_em', 'valor_original', 'desconto_concedido')
    search_fields   = ('responsavel__nome',)


@admin.register(AssinaturaRecorrente)
class AssinaturaRecorrenteAdmin(ModelAdmin):
    list_display  = ('aluno', 'responsavel', 'valor', 'status', 'inicio', 'fim')
    list_filter   = ('status',)
    search_fields = ('aluno__nome_completo', 'responsavel__nome', 'gateway_subscription_id')
    readonly_fields = ('criado_em',)
