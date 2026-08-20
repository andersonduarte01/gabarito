import calendar
from datetime import date, timedelta
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from .models import (
    AssinaturaRecorrente,
    CobrancaAluno,
    Renegociacao,
    StatusAssinaturaRecorrente,
    StatusCobranca,
    TabelaMensalidade,
)
from .services import financeiro_service


class _LeituraMixin:
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        papel = getattr(request, 'papel', None)
        if papel is None or papel.tipo not in ('DIRETOR', 'FUNCIONARIO'):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def _ctx(self, request, **extra):
        return {'usuario': request.user, 'escola': request.escola, 'papel': request.papel, **extra}


class _DiretorMixin:
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        papel = getattr(request, 'papel', None)
        if papel is None or papel.tipo != 'DIRETOR':
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def _ctx(self, request, **extra):
        return {'usuario': request.user, 'escola': request.escola, 'papel': request.papel, **extra}


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

class DashboardFinanceiroView(_LeituraMixin, View):
    template_name = 'financeiro/dashboard.html'

    def get(self, request):
        escola = request.escola
        hoje   = date.today()
        qs     = CobrancaAluno.objects.filter(aluno__escola=escola)

        # ── Bloco 1 — Receita do ano ──────────────────────────────────────────
        totais = qs.aggregate(
            receita_prevista=Sum(
                'valor_final',
                filter=Q(status__in=[
                    StatusCobranca.PREVISTA,
                    StatusCobranca.PENDENTE,
                    StatusCobranca.PAGO,
                    StatusCobranca.VENCIDO,
                ]),
            ),
            receita_realizada=Sum('valor_final', filter=Q(status=StatusCobranca.PAGO)),
            a_receber=Sum('valor_final',        filter=Q(status=StatusCobranca.PENDENTE)),
            em_atraso=Sum('valor_final',        filter=Q(status=StatusCobranca.VENCIDO)),
        )
        receita_prevista  = totais['receita_prevista']  or Decimal('0')
        receita_realizada = totais['receita_realizada'] or Decimal('0')
        a_receber         = totais['a_receber']         or Decimal('0')
        em_atraso         = totais['em_atraso']         or Decimal('0')

        # ── Bloco 2 — Inadimplência ───────────────────────────────────────────
        base_emitidas = (
            receita_realizada + a_receber + em_atraso
        )
        taxa_inadimplencia = (
            (em_atraso / base_emitidas * 100).quantize(Decimal('0.1'))
            if base_emitidas else Decimal('0')
        )

        inadimplencia_extras = qs.filter(status=StatusCobranca.VENCIDO).aggregate(
            multas=Sum('valor_multa'),
            juros=Sum('valor_juros'),
            total_cobr=Count('id'),
        )
        inadimplencia_qtd      = inadimplencia_extras['total_cobr'] or 0
        total_multas_juros     = (
            (inadimplencia_extras['multas'] or Decimal('0'))
            + (inadimplencia_extras['juros'] or Decimal('0'))
        )

        por_aluno_vencido = (
            qs.filter(status=StatusCobranca.VENCIDO)
            .values('aluno_id')
            .annotate(qt=Count('id'))
        )
        alunos_1_mes   = por_aluno_vencido.filter(qt=1).count()
        alunos_2_mais  = por_aluno_vencido.filter(qt__gte=2).count()
        alunos_3_mais  = por_aluno_vencido.filter(qt__gte=3).count()

        # ── Bloco 3 — Fluxo esperado (próximos 3 meses) ───────────────────────
        fluxo_futuro = []
        for delta in range(1, 4):
            raw_month = hoje.month + delta
            year      = hoje.year + (raw_month - 1) // 12
            month     = (raw_month - 1) % 12 + 1
            mes_inicio = date(year, month, 1)
            mes_fim    = date(year, month, calendar.monthrange(year, month)[1])
            dados = qs.filter(
                status__in=[StatusCobranca.PREVISTA, StatusCobranca.PENDENTE],
                vencimento__range=(mes_inicio, mes_fim),
            ).aggregate(total=Sum('valor_final'), qt=Count('id'))
            fluxo_futuro.append({
                'mes':   mes_inicio,
                'total': dados['total'] or Decimal('0'),
                'qt':    dados['qt'] or 0,
            })

        # percentual relativo ao maior mês (para barra proporcional)
        fluxo_max = max((f['total'] for f in fluxo_futuro), default=Decimal('0'))
        for f in fluxo_futuro:
            f['pct'] = int(f['total'] / fluxo_max * 100) if fluxo_max else 0

        # ── Bloco 4 — Alertas ─────────────────────────────────────────────────
        vencem_7_dias = qs.filter(
            status=StatusCobranca.PENDENTE,
            vencimento__range=(hoje, hoje + timedelta(days=7)),
        ).count()

        renegociacoes_ativas = Renegociacao.objects.filter(escola=escola).count()
        assinaturas_ativas   = AssinaturaRecorrente.objects.filter(
            aluno__escola=escola,
            status=StatusAssinaturaRecorrente.ATIVA,
        ).count()

        # ── Bloco 5 — Receita por mês (ano corrente) ──────────────────────────
        ano_atual = hoje.year
        mensal_qs = (
            qs.filter(vencimento__year=ano_atual)
            .annotate(mes=TruncMonth('vencimento'))
            .values('mes')
            .annotate(
                previsto=Sum(
                    'valor_final',
                    filter=Q(status__in=[
                        StatusCobranca.PREVISTA,
                        StatusCobranca.PENDENTE,
                        StatusCobranca.PAGO,
                        StatusCobranca.VENCIDO,
                    ]),
                ),
                realizado=Sum('valor_final',   filter=Q(status=StatusCobranca.PAGO)),
                inadimplente=Sum('valor_final', filter=Q(status=StatusCobranca.VENCIDO)),
            )
            .order_by('mes')
        )
        mensal_por_mes = {r['mes'].month: r for r in mensal_qs}
        tabela_mensal = []
        for m in range(1, 13):
            r = mensal_por_mes.get(m, {})
            tabela_mensal.append({
                'mes':         date(ano_atual, m, 1),
                'previsto':    r.get('previsto', None) or Decimal('0'),
                'realizado':   r.get('realizado', None) or Decimal('0'),
                'inadimplente': r.get('inadimplente', None) or Decimal('0'),
                'futuro':      m > hoje.month,
            })

        # ── Recentes ──────────────────────────────────────────────────────────
        recentes = (
            qs.select_related('aluno')
            .exclude(status=StatusCobranca.PREVISTA)
            .order_by('-criado_em')[:8]
        )

        return render(request, self.template_name, self._ctx(
            request,
            # bloco 1
            receita_prevista=receita_prevista,
            receita_realizada=receita_realizada,
            a_receber=a_receber,
            em_atraso=em_atraso,
            # bloco 2
            taxa_inadimplencia=taxa_inadimplencia,
            inadimplencia_qtd=inadimplencia_qtd,
            total_multas_juros=total_multas_juros,
            alunos_1_mes=alunos_1_mes,
            alunos_2_mais=alunos_2_mais,
            alunos_3_mais=alunos_3_mais,
            # bloco 3
            fluxo_futuro=fluxo_futuro,
            # bloco 4
            vencem_7_dias=vencem_7_dias,
            renegociacoes_ativas=renegociacoes_ativas,
            assinaturas_ativas=assinaturas_ativas,
            # bloco 5
            tabela_mensal=tabela_mensal,
            ano_atual=ano_atual,
            # recentes
            recentes=recentes,
        ))


# ---------------------------------------------------------------------------
# Cobranças
# ---------------------------------------------------------------------------

class ListarCobrancasView(_LeituraMixin, View):
    template_name = 'financeiro/lista_cobrancas.html'

    def get(self, request):
        escola = request.escola
        qs = (
            CobrancaAluno.objects
            .filter(aluno__escola=escola)
            .select_related('aluno')
            .prefetch_related('aluno__responsaveis__responsavel')
            .order_by('-vencimento', '-criado_em')
        )
        status_f = request.GET.get('status', '')
        tipo_f   = request.GET.get('tipo', '')
        if status_f:
            qs = qs.filter(status=status_f)
        if tipo_f:
            qs = qs.filter(tipo=tipo_f)

        from .models import TipoCobranca
        return render(request, self.template_name, self._ctx(
            request,
            cobrancas=qs,
            status_choices=StatusCobranca.choices,
            tipo_choices=TipoCobranca.choices,
            filtros={'status': status_f, 'tipo': tipo_f},
        ))


class DetalheCobrancaView(_LeituraMixin, View):
    template_name = 'financeiro/detalhe_cobranca.html'

    def get(self, request, pk):
        from apps.aluno.models import MatriculaTurma
        from apps.responsavel.models import VinculoResponsavelAluno
        from decimal import Decimal

        cobranca       = self._get(request, pk)
        total_pago     = cobranca.total_pago
        valor_restante = cobranca.valor_final - total_pago
        pct_pago       = int(total_pago / cobranca.valor_final * 100) if cobranca.valor_final else 0

        matricula_ativa = (
            MatriculaTurma.objects
            .filter(aluno=cobranca.aluno, ativo=True)
            .select_related('turma__serie', 'ano_letivo')
            .first()
        )
        responsaveis = list(
            VinculoResponsavelAluno.objects
            .filter(aluno=cobranca.aluno, ativo=True)
            .select_related('responsavel')
            .order_by('responsavel__nome')
        )
        pagamentos = list(
            cobranca.pagamentos.select_related('registrado_por').order_by('-pago_em')
        )

        forma_choices = [
            ('DINHEIRO',     'banknote',          'Dinheiro'),
            ('PIX',          'qr-code',           'Pix'),
            ('CARTAO',       'credit-card',       'Cartão'),
            ('BOLETO',       'file-text',         'Boleto'),
            ('TRANSFERENCIA','arrow-right-left',  'Transfer.'),
        ]

        return render(request, self.template_name, self._ctx(
            request,
            cobranca=cobranca,
            pagamentos=pagamentos,
            total_pago=total_pago,
            valor_restante=valor_restante,
            pct_pago=pct_pago,
            matricula_ativa=matricula_ativa,
            responsaveis=responsaveis,
            forma_choices=forma_choices,
        ))

    def _get(self, request, pk):
        return get_object_or_404(
            CobrancaAluno.objects
            .select_related('aluno', 'criado_por', 'reemissao_de')
            .prefetch_related('aluno__responsaveis__responsavel'),
            pk=pk,
            aluno__escola=request.escola,
        )


class CriarCobrancaAvulsaView(_LeituraMixin, View):
    template_name = 'financeiro/form_cobranca_avulsa.html'

    def get(self, request):
        from apps.aluno.models import Aluno
        from .forms import CobrancaAvulsaForm
        aluno_id = request.GET.get('aluno')
        aluno_pre = None
        if aluno_id:
            from django.shortcuts import get_object_or_404
            aluno_pre = get_object_or_404(Aluno, pk=aluno_id, escola=request.escola)
        alunos = Aluno.objects.filter(escola=request.escola, ativo=True).order_by('nome_completo')
        return render(request, self.template_name, self._ctx(
            request,
            form=CobrancaAvulsaForm(),
            alunos=alunos,
            aluno_pre=aluno_pre,
        ))

    def post(self, request):
        from apps.aluno.models import Aluno
        from .forms import CobrancaAvulsaForm
        form  = CobrancaAvulsaForm(request.POST)
        alunos = Aluno.objects.filter(escola=request.escola, ativo=True).order_by('nome_completo')
        if form.is_valid():
            aluno_id = request.POST.get('aluno_id')
            aluno    = get_object_or_404(Aluno, pk=aluno_id, escola=request.escola)
            cd       = form.cleaned_data
            try:
                cobranca = financeiro_service.gerar_cobranca_avulsa(
                    aluno=aluno,
                    descricao=cd['descricao'],
                    valor=cd['valor'],
                    vencimento=cd['vencimento'],
                    gateway=cd['gateway'],
                    criado_por=request.user,
                )
                messages.success(request, 'Cobrança avulsa gerada com sucesso.')
                return redirect('financeiro:detalhe_cobranca', pk=cobranca.pk)
            except Exception as exc:
                messages.error(request, f'Erro: {exc}')
        return render(request, self.template_name, self._ctx(
            request, form=form, alunos=alunos, aluno_pre=None,
        ))


class RegistrarPagamentoView(_LeituraMixin, View):

    def get(self, request, pk):
        # Modal está em detalhe_cobranca.html — GET redireciona para lá
        return redirect('financeiro:detalhe_cobranca', pk=pk)

    def post(self, request, pk):
        cobranca = get_object_or_404(CobrancaAluno, pk=pk, aluno__escola=request.escola)
        valor_pago      = request.POST.get('valor_pago')
        forma_pagamento = request.POST.get('forma_pagamento')
        observacao      = request.POST.get('observacao', '')
        try:
            financeiro_service.registrar_pagamento(
                cobranca=cobranca,
                valor_pago=valor_pago,
                forma_pagamento=forma_pagamento,
                registrado_por=request.user,
                observacao=observacao,
            )
            messages.success(request, 'Pagamento registrado com sucesso.')
        except (ValueError, Exception) as exc:
            messages.error(request, str(exc))
        return redirect('financeiro:detalhe_cobranca', pk=pk)


class ReciboCobrancaView(_LeituraMixin, View):
    template_name = 'financeiro/recibo.html'

    def get(self, request, pk):
        from apps.aluno.models import MatriculaTurma
        from apps.responsavel.models import VinculoResponsavelAluno

        cobranca = get_object_or_404(
            CobrancaAluno.objects
            .select_related('aluno__escola', 'criado_por')
            .prefetch_related('aluno__responsaveis__responsavel', 'pagamentos__registrado_por'),
            pk=pk,
            aluno__escola=request.escola,
        )
        matricula_ativa = (
            MatriculaTurma.objects
            .filter(aluno=cobranca.aluno, ativo=True)
            .select_related('turma__serie', 'ano_letivo')
            .first()
        )
        responsaveis = list(
            VinculoResponsavelAluno.objects
            .filter(aluno=cobranca.aluno, ativo=True)
            .select_related('responsavel')
            .order_by('responsavel__nome')
        )
        pagamentos     = list(cobranca.pagamentos.select_related('registrado_por').order_by('pago_em'))
        total_pago     = cobranca.total_pago
        valor_restante = cobranca.valor_final - total_pago
        formato        = request.GET.get('formato', 'a4')
        if formato not in ('a4', '80mm', '58mm'):
            formato = 'a4'

        return render(request, self.template_name, self._ctx(
            request,
            cobranca=cobranca,
            matricula_ativa=matricula_ativa,
            responsaveis=responsaveis,
            pagamentos=pagamentos,
            total_pago=total_pago,
            valor_restante=valor_restante,
            formato=formato,
        ))


class ReemitirCobrancaView(_LeituraMixin, View):
    def post(self, request, pk):
        cobranca = get_object_or_404(CobrancaAluno, pk=pk, aluno__escola=request.escola)
        try:
            nova = financeiro_service.reemitir(cobranca, request.user)
            messages.success(request, 'Cobrança reemitida com sucesso.')
            return redirect('financeiro:detalhe_cobranca', pk=nova.pk)
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect('financeiro:detalhe_cobranca', pk=pk)


class CancelarCobrancaView(_DiretorMixin, View):
    def post(self, request, pk):
        cobranca = get_object_or_404(CobrancaAluno, pk=pk, aluno__escola=request.escola)
        try:
            financeiro_service.cancelar(cobranca, request.user)
            messages.success(request, 'Cobrança cancelada.')
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect('financeiro:lista_cobrancas')


# ---------------------------------------------------------------------------
# TabelaMensalidade — exclusivo do Diretor
# ---------------------------------------------------------------------------

class ListarTabelaView(_DiretorMixin, View):
    template_name = 'financeiro/lista_tabela.html'

    def get(self, request):
        tabelas = (
            TabelaMensalidade.objects
            .filter(escola=request.escola)
            .select_related('serie')
            .order_by('serie__segmento', 'serie__ordem')
        )
        return render(request, self.template_name, self._ctx(request, tabelas=tabelas))


class CriarTabelaView(_DiretorMixin, View):
    template_name = 'financeiro/form_tabela.html'

    def get(self, request):
        from .forms import TabelaMensalidadeForm
        return render(request, self.template_name, self._ctx(
            request, form=TabelaMensalidadeForm(escola=request.escola), editando=False,
        ))

    def post(self, request):
        from .forms import TabelaMensalidadeForm
        form = TabelaMensalidadeForm(request.POST, escola=request.escola)
        if form.is_valid():
            cd = form.cleaned_data
            try:
                financeiro_service.criar_tabela_mensalidade(
                    escola=request.escola,
                    serie=cd.get('serie'),
                    valor_matricula=cd['valor_matricula'],
                    valor_mensalidade=cd['valor_mensalidade'],
                    ativo=cd.get('ativo', True),
                )
                messages.success(request, 'Tabela de mensalidade criada.')
                return redirect('financeiro:lista_tabela')
            except ValueError as exc:
                messages.error(request, str(exc))
        return render(request, self.template_name, self._ctx(
            request, form=form, editando=False,
        ))


class EditarTabelaView(_DiretorMixin, View):
    template_name = 'financeiro/form_tabela.html'

    def _get(self, request, pk):
        return get_object_or_404(TabelaMensalidade, pk=pk, escola=request.escola)

    def get(self, request, pk):
        from .forms import TabelaMensalidadeForm
        tabela = self._get(request, pk)
        form = TabelaMensalidadeForm(escola=request.escola, initial={
            'serie':             tabela.serie,
            'valor_matricula':   tabela.valor_matricula,
            'valor_mensalidade': tabela.valor_mensalidade,
            'ativo':             tabela.ativo,
        })
        return render(request, self.template_name, self._ctx(
            request, form=form, tabela=tabela, editando=True,
        ))

    def post(self, request, pk):
        from .forms import TabelaMensalidadeForm
        tabela = self._get(request, pk)
        form   = TabelaMensalidadeForm(request.POST, escola=request.escola)
        if form.is_valid():
            cd = form.cleaned_data
            try:
                financeiro_service.editar_tabela_mensalidade(
                    tabela=tabela,
                    valor_matricula=cd['valor_matricula'],
                    valor_mensalidade=cd['valor_mensalidade'],
                    ativo=cd.get('ativo', True),
                )
                messages.success(request, 'Tabela atualizada.')
                return redirect('financeiro:lista_tabela')
            except ValueError as exc:
                messages.error(request, str(exc))
        return render(request, self.template_name, self._ctx(
            request, form=form, tabela=tabela, editando=True,
        ))


class ReajustarMensalidadeView(_DiretorMixin, View):
    template_name = 'financeiro/form_reajuste.html'

    def get(self, request):
        from .forms import ReajusteForm
        return render(request, self.template_name, self._ctx(
            request, form=ReajusteForm(escola=request.escola),
        ))

    def post(self, request):
        from .forms import ReajusteForm
        form = ReajusteForm(request.POST, escola=request.escola)
        if form.is_valid():
            cd = form.cleaned_data
            try:
                count = financeiro_service.reajustar_mensalidade(
                    escola=request.escola,
                    serie=cd.get('serie'),
                    novo_valor=cd['novo_valor_mensalidade'],
                    a_partir_de=cd['a_partir_de'],
                    usuario=request.user,
                )
                messages.success(request, f'Reajuste aplicado. {count} cobrança(s) PREVISTA(s) atualizada(s).')
                return redirect('financeiro:lista_tabela')
            except ValueError as exc:
                messages.error(request, str(exc))
        return render(request, self.template_name, self._ctx(
            request, form=form,
        ))


# ---------------------------------------------------------------------------
# Renegociação — exclusivo do Diretor
# ---------------------------------------------------------------------------

class RenegociacaoView(_DiretorMixin, View):
    template_name = 'financeiro/form_renegociacao.html'

    def get(self, request):
        from apps.responsavel.models import PerfilResponsavel
        from .forms import RenegociacaoForm
        responsavel_id = request.GET.get('responsavel')
        responsavel    = None
        cobrancas_vencidas = []
        if responsavel_id:
            responsavel = get_object_or_404(PerfilResponsavel, pk=responsavel_id, escola=request.escola)
            cobrancas_vencidas = (
                CobrancaAluno.objects
                .filter(
                    aluno__responsaveis__responsavel=responsavel,
                    aluno__responsaveis__ativo=True,
                    aluno__escola=request.escola,
                    status__in=[StatusCobranca.PENDENTE, StatusCobranca.VENCIDO],
                )
                .distinct()
                .order_by('vencimento')
            )
        return render(request, self.template_name, self._ctx(
            request,
            form=RenegociacaoForm(),
            responsavel=responsavel,
            cobrancas_vencidas=cobrancas_vencidas,
        ))

    def post(self, request):
        from .forms import RenegociacaoForm
        form = RenegociacaoForm(request.POST)
        ids  = request.POST.getlist('cobrancas_ids')
        if form.is_valid() and ids:
            cobrancas = CobrancaAluno.objects.filter(pk__in=ids, aluno__escola=request.escola)
            cd = form.cleaned_data
            try:
                financeiro_service.renegociar(
                    cobrancas_originais=cobrancas,
                    valor_negociado=cd['valor_negociado'],
                    motivo=cd['motivo'],
                    aprovado_por=request.user,
                )
                messages.success(request, 'Renegociação registrada com sucesso.')
                return redirect('financeiro:lista_cobrancas')
            except (ValueError, Exception) as exc:
                messages.error(request, str(exc))
        return render(request, self.template_name, self._ctx(request, form=form))


# ---------------------------------------------------------------------------
# Webhook stub
# ---------------------------------------------------------------------------

class WebhookMercadoPagoView(View):
    def post(self, request):
        import json
        try:
            payload = json.loads(request.body)
        except Exception:
            return JsonResponse({'erro': 'payload inválido'}, status=400)
        financeiro_service.processar_webhook('MERCADO_PAGO', payload)
        return JsonResponse({'ok': True})
