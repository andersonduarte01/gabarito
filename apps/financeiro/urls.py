from django.urls import path

from . import views

app_name = 'financeiro'

urlpatterns = [
    # Dashboard
    path('',                                    views.DashboardFinanceiroView.as_view(),     name='dashboard'),

    # Cobranças
    path('cobrancas/',                          views.ListarCobrancasView.as_view(),         name='lista_cobrancas'),
    path('cobrancas/nova/',                     views.CriarCobrancaAvulsaView.as_view(),     name='criar_cobranca'),
    path('cobrancas/<int:pk>/',                 views.DetalheCobrancaView.as_view(),         name='detalhe_cobranca'),
    path('cobrancas/<int:pk>/pagar/',           views.RegistrarPagamentoView.as_view(),      name='pagar_cobranca'),
    path('cobrancas/<int:pk>/recibo/',          views.ReciboCobrancaView.as_view(),          name='recibo_cobranca'),
    path('cobrancas/<int:pk>/reemitir/',        views.ReemitirCobrancaView.as_view(),        name='reemitir_cobranca'),
    path('cobrancas/<int:pk>/cancelar/',        views.CancelarCobrancaView.as_view(),        name='cancelar_cobranca'),

    # Renegociação (exclusivo Diretor)
    path('renegociacao/',                       views.RenegociacaoView.as_view(),            name='renegociacao'),

    # Tabela de Mensalidade (exclusivo Diretor)
    path('tabela/',                             views.ListarTabelaView.as_view(),            name='lista_tabela'),
    path('tabela/nova/',                        views.CriarTabelaView.as_view(),             name='criar_tabela'),
    path('tabela/<int:pk>/editar/',             views.EditarTabelaView.as_view(),            name='editar_tabela'),
    path('tabela/reajuste/',                    views.ReajustarMensalidadeView.as_view(),    name='reajuste'),

    # Webhook
    path('webhook/mercadopago/',                views.WebhookMercadoPagoView.as_view(),      name='webhook_mp'),
]
