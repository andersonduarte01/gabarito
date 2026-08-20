from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from .forms import CriarResponsavelForm, CriarSemAcessoForm, EditarResponsavelForm, VincularAlunoForm
from .models import PerfilResponsavel, VinculoResponsavelAluno
from .services import responsavel_service


_ESCRITA = ('DIRETOR', 'FUNCIONARIO')
_LEITURA = ('DIRETOR', 'FUNCIONARIO')


class _LeituraMixin:
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        papel = getattr(request, 'papel', None)
        if papel is None or papel.tipo not in _LEITURA:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def _ctx(self, request, **extra):
        return {'usuario': request.user, 'escola': request.escola, 'papel': request.papel, **extra}


class _EscritaMixin:
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        papel = getattr(request, 'papel', None)
        if papel is None or papel.tipo not in _ESCRITA:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def _ctx(self, request, **extra):
        return {'usuario': request.user, 'escola': request.escola, 'papel': request.papel, **extra}


class BuscarResponsavelView(_LeituraMixin, View):
    def get(self, request):
        from django.db.models import Q
        q = request.GET.get('q', '').strip()
        if len(q) < 2:
            return JsonResponse({'results': []})
        escola = request.escola
        responsaveis = (
            PerfilResponsavel.objects
            .filter(Q(escola=escola) | Q(vinculos_aluno__aluno__escola=escola))
            .filter(Q(nome__icontains=q) | Q(usuario__email__icontains=q))
            .distinct()
            .select_related('usuario')
            .order_by('nome')[:10]
        )
        results = [
            {'id': r.pk, 'text': r.nome, 'email': r.email or ''}
            for r in responsaveis
        ]
        return JsonResponse({'results': results})


class ListarResponsaveisView(_LeituraMixin, View):
    template_name = 'responsavel/lista.html'

    def get(self, request):
        from django.db.models import Q
        escola = request.escola
        responsaveis = (
            PerfilResponsavel.objects
            .filter(Q(escola=escola) | Q(vinculos_aluno__aluno__escola=escola))
            .distinct()
            .prefetch_related('vinculos_aluno__aluno')
            .order_by('nome')
        )
        return render(request, self.template_name, self._ctx(request, responsaveis=responsaveis))


class CriarResponsavelView(_EscritaMixin, View):
    template_name = 'responsavel/form_responsavel.html'

    def get(self, request):
        tipo = request.GET.get('tipo', 'acesso')
        form_cls = CriarResponsavelForm if tipo == 'acesso' else CriarSemAcessoForm
        form = form_cls(escola=request.escola)
        return render(request, self.template_name, self._ctx(request, form=form, tipo=tipo))

    def post(self, request):
        tipo = request.POST.get('tipo', 'acesso')
        form_cls = CriarResponsavelForm if tipo == 'acesso' else CriarSemAcessoForm
        form = form_cls(request.POST, request.FILES, escola=request.escola)
        if form.is_valid():
            cd = form.cleaned_data
            try:
                _campos_vinculo = {'aluno', 'parentesco'}
                if tipo == 'acesso':
                    perfil_dados = {
                        k: v for k, v in cd.items()
                        if k not in {'nome', 'email', 'senha', 'confirmar_senha'} | _campos_vinculo
                    }
                    perfil = responsavel_service.criar(
                        escola=request.escola,
                        usuario_dados={'nome': cd['nome'], 'email': cd['email'], 'senha': cd.get('senha')},
                        perfil_dados=perfil_dados,
                    )
                else:
                    perfil_dados = {k: v for k, v in cd.items() if k not in _campos_vinculo}
                    perfil = responsavel_service.criar_sem_acesso(
                        escola=request.escola, perfil_dados=perfil_dados,
                    )
                if cd.get('aluno') and cd.get('parentesco'):
                    responsavel_service.vincular_aluno(
                        perfil=perfil,
                        aluno=cd['aluno'],
                        dados={'parentesco': cd['parentesco']},
                    )
                messages.success(request, f'Responsável {cd["nome"]} cadastrado com sucesso.')
                return redirect('responsavel:detalhe', pk=perfil.pk)
            except Exception as exc:
                messages.error(request, f'Erro: {exc}')
        return render(request, self.template_name, self._ctx(request, form=form, tipo=tipo))


class DetalheResponsavelView(_LeituraMixin, View):
    template_name = 'responsavel/detalhe.html'

    def get(self, request, pk):
        from django.db.models import Q
        responsavel = get_object_or_404(
            PerfilResponsavel.objects
            .filter(Q(escola=request.escola) | Q(vinculos_aluno__aluno__escola=request.escola))
            .distinct(),
            pk=pk,
        )
        vinculos_ativos = (
            VinculoResponsavelAluno.objects
            .filter(responsavel=responsavel, ativo=True)
            .select_related('aluno')
            .order_by('aluno__nome_completo')
        )
        vinculo_form = VincularAlunoForm(escola=request.escola)
        return render(request, self.template_name, self._ctx(
            request, responsavel=responsavel, vinculo_form=vinculo_form,
            vinculos_ativos=vinculos_ativos,
        ))


class EditarResponsavelView(_EscritaMixin, View):
    template_name = 'responsavel/form_responsavel.html'

    def _get(self, request, pk):
        from django.db.models import Q
        return get_object_or_404(
            PerfilResponsavel.objects
            .filter(Q(escola=request.escola) | Q(vinculos_aluno__aluno__escola=request.escola))
            .distinct(),
            pk=pk,
        )

    def get(self, request, pk):
        responsavel = self._get(request, pk)
        form = EditarResponsavelForm(instance=responsavel)
        return render(request, self.template_name, self._ctx(
            request, form=form, tipo='editar', responsavel=responsavel,
        ))

    def post(self, request, pk):
        responsavel = self._get(request, pk)
        form = EditarResponsavelForm(request.POST, request.FILES, instance=responsavel)
        if form.is_valid():
            responsavel_service.editar(responsavel, form.cleaned_data)
            messages.success(request, 'Responsável atualizado.')
            return redirect('responsavel:detalhe', pk=responsavel.pk)
        return render(request, self.template_name, self._ctx(
            request, form=form, tipo='editar', responsavel=responsavel,
        ))


class VincularAlunoView(_EscritaMixin, View):
    def post(self, request, pk):
        from django.db.models import Q
        responsavel = get_object_or_404(
            PerfilResponsavel.objects
            .filter(Q(escola=request.escola) | Q(vinculos_aluno__aluno__escola=request.escola))
            .distinct(),
            pk=pk,
        )
        form = VincularAlunoForm(request.POST, escola=request.escola)
        if form.is_valid():
            cd = form.cleaned_data
            try:
                responsavel_service.vincular_aluno(
                    perfil=responsavel,
                    aluno=cd['aluno'],
                    dados={'parentesco': cd['parentesco']},
                )
                messages.success(request, f'Aluno {cd["aluno"].nome_completo} vinculado.')
            except Exception as exc:
                messages.error(request, f'Erro: {exc}')
        else:
            messages.error(request, 'Dados inválidos.')
        return redirect('responsavel:detalhe', pk=responsavel.pk)


class DesvincularAlunoView(_EscritaMixin, View):
    def post(self, request, pk, vinculo_pk):
        from django.db.models import Q
        responsavel = get_object_or_404(
            PerfilResponsavel.objects
            .filter(Q(escola=request.escola) | Q(vinculos_aluno__aluno__escola=request.escola))
            .distinct(),
            pk=pk,
        )
        vinculo = get_object_or_404(VinculoResponsavelAluno, pk=vinculo_pk, responsavel=responsavel)
        responsavel_service.desvincular_aluno(vinculo)
        messages.success(request, 'Vínculo removido.')
        next_url = request.POST.get('next', '').strip()
        from django.utils.http import url_has_allowed_host_and_scheme
        if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            return redirect(next_url)
        return redirect('responsavel:detalhe', pk=responsavel.pk)


# ---------------------------------------------------------------------------
# Portal do Responsável
# ---------------------------------------------------------------------------

class _ResponsavelMixin:
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        papel = getattr(request, 'papel', None)
        if papel is None or papel.tipo != 'RESPONSAVEL':
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def _ctx(self, request, **extra):
        return {'usuario': request.user, 'escola': request.escola, 'papel': request.papel, **extra}


class DashboardResponsavelView(_ResponsavelMixin, View):
    template_name = 'responsavel/portal_dashboard.html'

    def get(self, request):
        from apps.comunicado.models import Comunicado
        from apps.agenda.models import Evento
        from apps.boletim.models import SituacaoPeriodo
        import datetime

        try:
            perfil = request.user.perfil_responsavel
        except Exception:
            perfil = None

        filhos_data = []
        total_alertas = 0

        if perfil:
            vinculos = (
                perfil.vinculos_aluno
                .filter(ativo=True)
                .select_related('aluno')
            )
            for v in vinculos:
                aluno = v.aluno
                matricula = (
                    aluno.matriculas
                    .filter(ativo=True)
                    .select_related('turma__serie', 'ano_letivo')
                    .first()
                )
                alertas = 0
                if matricula:
                    alertas = aluno.resultados_periodo.filter(
                        ano_letivo=matricula.ano_letivo,
                        situacao_periodo__in=[
                            SituacaoPeriodo.RECUPERACAO,
                            SituacaoPeriodo.REPROVADO,
                        ],
                    ).count()
                total_alertas += alertas
                filhos_data.append({
                    'vinculo':   v,
                    'aluno':     aluno,
                    'matricula': matricula,
                    'alertas':   alertas,
                })

        comunicados_recentes = (
            Comunicado.objects
            .filter(escola=request.escola, publicada=True)
            .order_by('-criado_em')[:5]
        )
        proximos_eventos = (
            Evento.objects
            .filter(escola=request.escola, data_inicio__gte=datetime.date.today())
            .order_by('data_inicio', 'hora_inicio')[:5]
        )

        return render(request, self.template_name, self._ctx(
            request,
            active_nav='dashboard',
            perfil=perfil,
            filhos_data=filhos_data,
            total_alertas=total_alertas,
            comunicados_recentes=comunicados_recentes,
            proximos_eventos=proximos_eventos,
        ))


class BoletimFilhoView(_ResponsavelMixin, View):
    template_name = 'responsavel/portal_boletim_filho.html'

    def _get_perfil_e_filho(self, request, aluno_pk):
        from django.core.exceptions import PermissionDenied
        from apps.aluno.models import Aluno
        try:
            perfil = request.user.perfil_responsavel
        except Exception:
            raise PermissionDenied
        aluno = get_object_or_404(Aluno, pk=aluno_pk, escola=request.escola)
        if not perfil.vinculos_aluno.filter(aluno=aluno, ativo=True).exists():
            raise PermissionDenied
        return perfil, aluno

    def get(self, request, aluno_pk):
        from collections import defaultdict
        from apps.boletim.models import ResultadoPeriodo, ResultadoAnual
        from apps.ano_letivo.models import PeriodoLetivo, TipoPeriodo

        perfil, aluno = self._get_perfil_e_filho(request, aluno_pk)

        matricula = aluno.matriculas.filter(ativo=True).select_related('ano_letivo').first()
        ano_letivo = periodos = None
        linhas = []

        if matricula:
            ano_letivo = matricula.ano_letivo
            periodos   = list(
                PeriodoLetivo.objects
                .filter(ano_letivo=ano_letivo, tipo=TipoPeriodo.LETIVO)
                .order_by('numero')
            )
            resultados = (
                ResultadoPeriodo.objects
                .filter(aluno=aluno, ano_letivo=ano_letivo)
                .select_related('materia', 'periodo_letivo')
            )
            matriz   = defaultdict(dict)
            mat_objs = {}
            for r in resultados:
                matriz[r.materia_id][r.periodo_letivo_id] = r
                mat_objs[r.materia_id] = r.materia

            anuais = {
                r.materia_id: r
                for r in ResultadoAnual.objects.filter(aluno=aluno, ano_letivo=ano_letivo)
            }
            for mid, materia in sorted(mat_objs.items(), key=lambda x: x[1].nome):
                linhas.append({
                    'materia': materia,
                    'colunas': [matriz[mid].get(p.pk) for p in periodos],
                    'anual':   anuais.get(mid),
                })

        return render(request, self.template_name, self._ctx(
            request,
            active_nav='dashboard',
            perfil=perfil,
            aluno=aluno,
            ano_letivo=ano_letivo,
            periodos=periodos or [],
            linhas=linhas,
        ))


class FrequenciaFilhoView(_ResponsavelMixin, View):
    template_name = 'responsavel/portal_frequencia_filho.html'

    def _get_perfil_e_filho(self, request, aluno_pk):
        from django.core.exceptions import PermissionDenied
        from apps.aluno.models import Aluno
        try:
            perfil = request.user.perfil_responsavel
        except Exception:
            raise PermissionDenied
        aluno = get_object_or_404(Aluno, pk=aluno_pk, escola=request.escola)
        if not perfil.vinculos_aluno.filter(aluno=aluno, ativo=True).exists():
            raise PermissionDenied
        return perfil, aluno

    def get(self, request, aluno_pk):
        from collections import defaultdict
        from apps.frequencia.models import PresencaAluno
        from apps.boletim.models import ResultadoPeriodo
        from apps.ano_letivo.models import PeriodoLetivo, TipoPeriodo

        perfil, aluno = self._get_perfil_e_filho(request, aluno_pk)

        matricula = aluno.matriculas.filter(ativo=True).select_related('ano_letivo').first()
        ano_letivo = periodos = None
        por_materia     = []
        faltas_recentes = []

        if matricula:
            ano_letivo = matricula.ano_letivo
            periodos   = list(
                PeriodoLetivo.objects
                .filter(ano_letivo=ano_letivo, tipo=TipoPeriodo.LETIVO)
                .order_by('numero')
            )
            resultados = (
                ResultadoPeriodo.objects
                .filter(aluno=aluno, ano_letivo=ano_letivo)
                .select_related('materia', 'periodo_letivo')
                .order_by('materia__nome', 'periodo_letivo__numero')
            )
            mat_map  = defaultdict(list)
            mat_nome = {}
            for r in resultados:
                mat_map[r.materia_id].append(r)
                mat_nome[r.materia_id] = r.materia.nome

            for mid, regs in sorted(mat_map.items(), key=lambda x: mat_nome[x[0]]):
                com_dados  = [r for r in regs if r.frequencia_percentual is not None]
                media_freq = (
                    sum(float(r.frequencia_percentual) for r in com_dados) / len(com_dados)
                    if com_dados else None
                )
                por_materia.append({
                    'materia':    regs[0].materia,
                    'periodos':   regs,
                    'media_freq': media_freq,
                })

            faltas_recentes = list(
                PresencaAluno.objects
                .filter(
                    aluno=aluno,
                    registro__ano_letivo=ano_letivo,
                    presente=False,
                    justificado=False,
                )
                .select_related('registro__materia', 'registro__periodo_letivo')
                .order_by('-registro__data')[:20]
            )

        return render(request, self.template_name, self._ctx(
            request,
            active_nav='dashboard',
            perfil=perfil,
            aluno=aluno,
            ano_letivo=ano_letivo,
            periodos=periodos or [],
            por_materia=por_materia,
            faltas_recentes=faltas_recentes,
        ))


class FinanceiroResponsavelView(_ResponsavelMixin, View):
    template_name = 'responsavel/portal_financeiro.html'

    def get(self, request):
        from apps.financeiro.models import CobrancaAluno, StatusCobranca

        try:
            perfil = request.user.perfil_responsavel
        except Exception:
            perfil = None

        filhos_financeiro = []
        total_pendente = 0
        total_vencido  = 0

        if perfil:
            vinculos = (
                perfil.vinculos_aluno
                .filter(ativo=True)
                .select_related('aluno')
                .order_by('aluno__nome_completo')
            )
            for v in vinculos:
                aluno = v.aluno
                cobranças = (
                    CobrancaAluno.objects
                    .filter(
                        aluno=aluno,
                        status__in=[
                            StatusCobranca.PENDENTE,
                            StatusCobranca.VENCIDO,
                            StatusCobranca.PAGO,
                        ],
                    )
                    .order_by('-vencimento')
                )
                pen = sum(c.valor_final for c in cobranças if c.status == StatusCobranca.PENDENTE)
                ven = sum(c.valor_final for c in cobranças if c.status == StatusCobranca.VENCIDO)
                total_pendente += pen
                total_vencido  += ven
                filhos_financeiro.append({
                    'aluno':     aluno,
                    'vinculo':   v,
                    'cobranças': list(cobranças),
                    'pendente':  pen,
                    'vencido':   ven,
                })

        return render(request, self.template_name, self._ctx(
            request,
            active_nav='financeiro',
            perfil=perfil,
            filhos_financeiro=filhos_financeiro,
            total_pendente=total_pendente,
            total_vencido=total_vencido,
        ))


class PerfilResponsavelView(_ResponsavelMixin, View):
    template_name = 'responsavel/portal_perfil.html'

    def get(self, request):
        try:
            perfil = request.user.perfil_responsavel
        except Exception:
            perfil = None

        return render(request, self.template_name, self._ctx(
            request,
            active_nav='perfil',
            perfil=perfil,
        ))
