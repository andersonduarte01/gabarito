from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from apps.responsavel.services import responsavel_service

from apps.responsavel.models import VinculoResponsavelAluno

from .forms import AtivarAcessoForm, CriarAlunoForm, EditarAlunoForm, MatriculaTurmaForm, TrocarTurmaForm, VincularResponsavelForm
from .models import Aluno, MatriculaTurma
from .services import aluno_service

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


class ListarAlunosView(_LeituraMixin, View):
    template_name = 'aluno/lista.html'

    def get(self, request):
        from django.db.models import Exists, OuterRef
        escola = request.escola

        _mt_ativa = MatriculaTurma.objects.filter(aluno=OuterRef('pk'), ativo=True)

        qs = (
            Aluno.objects
            .filter(escola=escola)
            .annotate(tem_turma_ativa=Exists(_mt_ativa))
            .prefetch_related('matriculas__turma', 'matriculas__ano_letivo')
            .order_by('nome_completo')
        )
        busca     = request.GET.get('q', '').strip()
        ativo     = request.GET.get('ativo', '')
        turma     = request.GET.get('turma', '')
        if busca:
            qs = qs.filter(
                Q(nome_completo__icontains=busca) | Q(matricula__icontains=busca)
            )
        if ativo == '1':
            qs = qs.filter(ativo=True)
        elif ativo == '0':
            qs = qs.filter(ativo=False)
        if turma == 'sem_turma':
            qs = qs.filter(tem_turma_ativa=False)
        elif turma:
            qs = qs.filter(matriculas__turma_id=turma, matriculas__ativo=True)

        from apps.turma.models import Turma
        turmas = Turma.objects.filter(escola=escola, ativo=True).order_by('nome')

        sem_turma_count = (
            Aluno.objects
            .filter(escola=escola, ativo=True)
            .annotate(tem_turma_ativa=Exists(_mt_ativa))
            .filter(tem_turma_ativa=False)
            .count()
        )

        paginator = Paginator(qs, 15)
        page_obj = paginator.get_page(request.GET.get('page'))

        params = request.GET.copy()
        params.pop('page', None)
        query_string = params.urlencode()

        return render(request, self.template_name, self._ctx(
            request,
            page_obj=page_obj,
            total=paginator.count,
            turmas=turmas,
            sem_turma_count=sem_turma_count,
            filtros={'q': busca, 'ativo': ativo, 'turma': turma},
            query_string=query_string,
        ))


class CriarAlunoView(_EscritaMixin, View):
    template_name = 'aluno/form_aluno.html'

    def get(self, request):
        form         = CriarAlunoForm(escola=request.escola)
        limite_trial = aluno_service.get_limite_trial(request.escola)
        return render(request, self.template_name, self._ctx(
            request, form=form, editando=False, limite_trial=limite_trial,
        ))

    def post(self, request):
        from django.db import transaction
        form = CriarAlunoForm(request.POST, request.FILES, escola=request.escola)
        if form.is_valid():
            cd = form.cleaned_data
            try:
                with transaction.atomic():
                    aluno = aluno_service.criar(request.escola, {
                        'nome_completo':   cd['nome_completo'],
                        'data_nascimento': cd.get('data_nascimento'),
                        'cpf':             cd.get('cpf', ''),
                        'rg':              cd.get('rg', ''),
                        'foto':            cd.get('foto'),
                        'turma':           cd.get('turma'),
                        'ano_letivo':      cd.get('ano_letivo'),
                    }, criado_por=request.user)
                    if cd.get('resp_nome'):
                        perfil_dados = {
                            'nome':     cd['resp_nome'],
                            'telefone': cd.get('resp_telefone', ''),
                            'cpf':      cd.get('resp_cpf', ''),
                        }
                        if cd['resp_acesso'] == 'acesso':
                            perfil = responsavel_service.criar(
                                escola=request.escola,
                                usuario_dados={
                                    'nome':  cd['resp_nome'],
                                    'email': cd['resp_email'],
                                    'senha': cd['resp_senha'],
                                },
                                perfil_dados=perfil_dados,
                            )
                        else:
                            perfil = responsavel_service.criar_sem_acesso(
                                escola=request.escola,
                                perfil_dados=perfil_dados,
                            )
                        responsavel_service.vincular_aluno(
                            perfil=perfil,
                            aluno=aluno,
                            dados={'parentesco': cd['resp_parentesco']},
                        )
                messages.success(request, f'Aluno {cd["nome_completo"]} cadastrado com sucesso.')
                return redirect('aluno:detalhe', pk=aluno.pk)
            except ValueError as exc:
                messages.error(request, str(exc))
        limite_trial = aluno_service.get_limite_trial(request.escola)
        return render(request, self.template_name, self._ctx(
            request, form=form, editando=False, limite_trial=limite_trial,
        ))


class DetalheAlunoView(_LeituraMixin, View):
    template_name = 'aluno/detalhe.html'

    def get(self, request, pk):
        from apps.financeiro.models import CobrancaAluno, StatusCobranca, TipoCobranca

        aluno = get_object_or_404(
            Aluno.objects.prefetch_related(
                'matriculas__turma', 'matriculas__ano_letivo',
            ),
            pk=pk, escola=request.escola,
        )
        mat_form           = MatriculaTurmaForm(escola=request.escola)
        troca_form         = TrocarTurmaForm(escola=request.escola)
        acesso_form        = AtivarAcessoForm()
        vincular_resp_form = VincularResponsavelForm(escola=request.escola)
        vinculos_ativos = (
            VinculoResponsavelAluno.objects
            .filter(aluno=aluno, ativo=True)
            .select_related('responsavel__usuario')
            .order_by('responsavel__nome')
        )

        # IDs das matrículas ativas que ainda não têm cobranças de mensalidade geradas
        mats_sem_cobrancas = set()
        for mat in aluno.matriculas.filter(ativo=True):
            tem = CobrancaAluno.objects.filter(
                aluno=aluno,
                tipo=TipoCobranca.MENSALIDADE,
                competencia__year=mat.ano_letivo.ano,
            ).exclude(status=StatusCobranca.CANCELADO).exists()
            if not tem:
                mats_sem_cobrancas.add(mat.pk)

        return render(request, self.template_name, self._ctx(
            request, aluno=aluno, mat_form=mat_form, troca_form=troca_form,
            acesso_form=acesso_form, vincular_resp_form=vincular_resp_form,
            vinculos_ativos=vinculos_ativos,
            mats_sem_cobrancas=mats_sem_cobrancas,
        ))


class EditarAlunoView(_EscritaMixin, View):
    template_name = 'aluno/form_aluno.html'

    def _get_aluno(self, request, pk):
        return get_object_or_404(Aluno, pk=pk, escola=request.escola)

    def get(self, request, pk):
        aluno = self._get_aluno(request, pk)
        form  = EditarAlunoForm(instance=aluno)
        return render(request, self.template_name, self._ctx(request, form=form, editando=True, aluno=aluno))

    def post(self, request, pk):
        aluno = self._get_aluno(request, pk)
        form  = EditarAlunoForm(request.POST, request.FILES, instance=aluno)
        if form.is_valid():
            aluno_service.editar(aluno, form.cleaned_data)
            messages.success(request, 'Aluno atualizado com sucesso.')
            return redirect('aluno:detalhe', pk=aluno.pk)
        return render(request, self.template_name, self._ctx(request, form=form, editando=True, aluno=aluno))


class DesativarAlunoView(_EscritaMixin, View):
    def post(self, request, pk):
        aluno = get_object_or_404(Aluno, pk=pk, escola=request.escola)
        aluno_service.desativar(aluno)
        messages.success(request, f'{aluno.nome_completo} foi desativado.')
        return redirect('aluno:lista')


class ReativarAlunoView(_EscritaMixin, View):
    def post(self, request, pk):
        aluno = get_object_or_404(Aluno, pk=pk, escola=request.escola)
        aluno_service.reativar(aluno)
        messages.success(request, f'{aluno.nome_completo} foi reativado.')
        return redirect('aluno:lista')


class MatricularView(_EscritaMixin, View):
    def post(self, request, pk):
        aluno = get_object_or_404(Aluno, pk=pk, escola=request.escola)
        form  = MatriculaTurmaForm(request.POST, escola=request.escola)
        if form.is_valid():
            try:
                aluno_service.matricular(aluno, form.cleaned_data['turma'], form.cleaned_data['ano_letivo'], criado_por=request.user)
                messages.success(request, 'Aluno matriculado com sucesso.')
            except ValueError as exc:
                messages.error(request, str(exc))
        else:
            messages.error(request, 'Dados de matrícula inválidos.')
        return redirect('aluno:detalhe', pk=aluno.pk)


class TrocarTurmaView(_EscritaMixin, View):
    def post(self, request, mat_pk):
        matricula = get_object_or_404(
            MatriculaTurma, pk=mat_pk, aluno__escola=request.escola, ativo=True,
        )
        form = TrocarTurmaForm(request.POST, escola=request.escola)
        if form.is_valid():
            try:
                aluno_service.trocar_turma(
                    matricula,
                    form.cleaned_data['nova_turma'],
                    criado_por=request.user,
                )
                messages.success(request, 'Turma alterada com sucesso.')
            except ValueError as exc:
                messages.error(request, str(exc))
        else:
            messages.error(request, 'Turma inválida.')
        return redirect('aluno:detalhe', pk=matricula.aluno_id)


class TransferirView(_EscritaMixin, View):
    def post(self, request, mat_pk):
        matricula = get_object_or_404(
            MatriculaTurma, pk=mat_pk, aluno__escola=request.escola, ativo=True,
        )
        aluno_service.transferir(matricula)
        messages.success(request, f'{matricula.aluno.nome_completo} transferido(a).')
        return redirect('aluno:lista')


class EvadiemView(_EscritaMixin, View):
    def post(self, request, mat_pk):
        matricula = get_object_or_404(
            MatriculaTurma, pk=mat_pk, aluno__escola=request.escola, ativo=True,
        )
        aluno_service.evadir(matricula)
        messages.success(request, f'{matricula.aluno.nome_completo} marcado(a) como evadido(a).')
        return redirect('aluno:lista')


class ConcluirView(_EscritaMixin, View):
    def post(self, request, mat_pk):
        matricula = get_object_or_404(
            MatriculaTurma, pk=mat_pk, aluno__escola=request.escola, ativo=True,
        )
        aluno_service.concluir(matricula)
        messages.success(request, f'{matricula.aluno.nome_completo} marcado(a) como concluinte.')
        return redirect('aluno:detalhe', pk=matricula.aluno_id)


class AtivarAcessoView(_EscritaMixin, View):
    def post(self, request, pk):
        aluno = get_object_or_404(Aluno, pk=pk, escola=request.escola)
        if aluno.usuario_id:
            messages.warning(request, f'{aluno.nome_completo} já possui acesso ao sistema.')
            return redirect('aluno:detalhe', pk=aluno.pk)
        form = AtivarAcessoForm(request.POST)
        if form.is_valid():
            try:
                aluno_service.ativar_acesso(aluno, form.cleaned_data['email'], form.cleaned_data['senha'])
                messages.success(request, f'Acesso ativado para {aluno.nome_completo}.')
            except ValueError as exc:
                messages.error(request, str(exc))
        else:
            messages.error(request, 'Dados inválidos.')
        return redirect('aluno:detalhe', pk=aluno.pk)


class BuscarAlunoView(_LeituraMixin, View):
    def get(self, request):
        q = request.GET.get('q', '').strip()
        if len(q) < 2:
            return JsonResponse({'results': []})
        alunos = (
            Aluno.objects
            .filter(escola=request.escola, ativo=True)
            .filter(Q(nome_completo__icontains=q) | Q(matricula__icontains=q))
            .order_by('nome_completo')[:10]
        )
        results = [
            {'id': a.pk, 'text': a.nome_completo, 'matricula': a.matricula}
            for a in alunos
        ]
        return JsonResponse({'results': results})


class VincularResponsavelAlunoView(_EscritaMixin, View):
    def post(self, request, pk):
        aluno = get_object_or_404(Aluno, pk=pk, escola=request.escola)
        form  = VincularResponsavelForm(request.POST, escola=request.escola)
        if form.is_valid():
            cd = form.cleaned_data
            try:
                from apps.responsavel.services import responsavel_service
                responsavel_service.vincular_aluno(
                    perfil=cd['responsavel'],
                    aluno=aluno,
                    dados={'parentesco': cd['parentesco']},
                )
                messages.success(request, f'{cd["responsavel"].nome} vinculado(a) com sucesso.')
            except Exception as exc:
                messages.error(request, f'Erro: {exc}')
        else:
            messages.error(request, 'Dados inválidos.')
        return redirect('aluno:detalhe', pk=aluno.pk)


class GerarCobrancasAlunoView(_EscritaMixin, View):
    """Gera cobranças de matrícula+mensalidade para um aluno que ainda não as possui."""

    def post(self, request, pk, mat_pk):
        aluno     = get_object_or_404(Aluno, pk=pk, escola=request.escola)
        matricula = get_object_or_404(
            MatriculaTurma, pk=mat_pk, aluno=aluno, ativo=True,
        )
        from apps.financeiro.services import financeiro_service
        try:
            financeiro_service.gerar_ao_matricular(
                aluno=aluno,
                turma=matricula.turma,
                ano_letivo=matricula.ano_letivo,
                criado_por=request.user,
            )
            messages.success(request, 'Cobranças geradas com sucesso.')
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect('aluno:detalhe', pk=aluno.pk)


# ---------------------------------------------------------------------------
# Portal do Aluno
# ---------------------------------------------------------------------------

class _AlunoMixin:
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        papel = getattr(request, 'papel', None)
        if papel is None or papel.tipo != 'ALUNO':
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def _ctx(self, request, **extra):
        return {'usuario': request.user, 'escola': request.escola, 'papel': request.papel, **extra}


class DashboardAlunoView(_AlunoMixin, View):
    template_name = 'aluno/portal_dashboard.html'

    def get(self, request):
        from apps.boletim.models import ResultadoPeriodo
        from apps.avaliacao.models import Avaliacao
        from apps.comunicado.models import Comunicado
        from apps.ano_letivo.models import PeriodoLetivo
        from django.db.models import Avg
        import datetime

        try:
            aluno = request.user.aluno
        except Exception:
            aluno = None

        matricula_ativa = ano_letivo = periodo_atual = None
        resultados_periodo = []
        avaliacoes_proximas = []
        freq_media = None

        if aluno:
            matricula_ativa = (
                aluno.matriculas
                .filter(ativo=True)
                .select_related('turma__serie', 'ano_letivo')
                .first()
            )
            if matricula_ativa:
                ano_letivo = matricula_ativa.ano_letivo
                periodo_atual = (
                    PeriodoLetivo.objects
                    .filter(ano_letivo=ano_letivo)
                    .order_by('-numero')
                    .first()
                )
                resultados_qs = (
                    ResultadoPeriodo.objects
                    .filter(aluno=aluno, ano_letivo=ano_letivo, periodo_letivo=periodo_atual)
                    .select_related('materia', 'periodo_letivo')
                    .order_by('materia__nome')
                ) if periodo_atual else ResultadoPeriodo.objects.none()

                freq_media = resultados_qs.aggregate(
                    Avg('frequencia_percentual')
                )['frequencia_percentual__avg']
                resultados_periodo = list(resultados_qs)

                from apps.avaliacao.models import StatusAvaliacao
                avaliacoes_proximas = (
                    Avaliacao.objects
                    .filter(
                        turma=matricula_ativa.turma,
                        ano_letivo=ano_letivo,
                        status=StatusAvaliacao.PUBLICADA,
                        data_aplicacao__gte=datetime.date.today(),
                    )
                    .select_related('materia')
                    .order_by('data_aplicacao')[:5]
                )

        comunicados_recentes = (
            Comunicado.objects
            .filter(escola=request.escola, publicada=True)
            .order_by('-criado_em')[:5]
        )

        return render(request, self.template_name, self._ctx(
            request,
            active_nav='dashboard',
            aluno=aluno,
            matricula_ativa=matricula_ativa,
            ano_letivo=ano_letivo,
            periodo_atual=periodo_atual,
            freq_media=freq_media,
            resultados_periodo=resultados_periodo,
            avaliacoes_proximas=avaliacoes_proximas,
            comunicados_recentes=comunicados_recentes,
        ))


class ListarAvaliacoesAlunoView(_AlunoMixin, View):
    template_name = 'aluno/portal_avaliacoes.html'

    def get(self, request):
        from apps.avaliacao.models import Avaliacao, StatusAvaliacao, ModalidadeAvaliacao
        from apps.avaliacao.services import avaliacao_service

        try:
            aluno = request.user.aluno
        except Exception:
            aluno = None

        avaliacoes_data = []
        if aluno:
            matricula = aluno.matriculas.filter(ativo=True).select_related('turma', 'ano_letivo').first()
            if matricula:
                qs = (
                    Avaliacao.objects
                    .filter(
                        turma=matricula.turma,
                        ano_letivo=matricula.ano_letivo,
                        status=StatusAvaliacao.PUBLICADA,
                        modalidade=ModalidadeAvaliacao.ONLINE,
                    )
                    .select_related('materia')
                    .order_by('data_aplicacao')
                )
                for av in qs:
                    avaliacoes_data.append({
                        'avaliacao':   av,
                        'respondida':  avaliacao_service.ja_respondeu(av, aluno),
                    })

        return render(request, self.template_name, self._ctx(
            request,
            active_nav='avaliacoes',
            aluno=aluno,
            avaliacoes_data=avaliacoes_data,
        ))


class ResponderAvaliacaoView(_AlunoMixin, View):
    template_name = 'aluno/portal_avaliacao_responder.html'

    def _get_aluno_e_avaliacao(self, request, pk):
        from apps.avaliacao.models import Avaliacao, StatusAvaliacao, ModalidadeAvaliacao
        from django.core.exceptions import PermissionDenied

        avaliacao = get_object_or_404(
            Avaliacao,
            pk=pk,
            escola=request.escola,
            status=StatusAvaliacao.PUBLICADA,
            modalidade=ModalidadeAvaliacao.ONLINE,
        )
        try:
            aluno = request.user.aluno
        except Exception:
            raise PermissionDenied
        if not aluno.matriculas.filter(ativo=True, turma=avaliacao.turma).exists():
            raise PermissionDenied
        return avaliacao, aluno

    def get(self, request, pk):
        from apps.avaliacao.services import avaliacao_service
        avaliacao, aluno = self._get_aluno_e_avaliacao(request, pk)

        if avaliacao_service.ja_respondeu(avaliacao, aluno):
            return redirect('aluno:portal_avaliacao_resultado', pk=pk)

        questoes = list(avaliacao.questoes.prefetch_related('opcoes').all())
        if avaliacao.embaralhar_questoes:
            import random
            random.shuffle(questoes)

        return render(request, self.template_name, self._ctx(
            request,
            active_nav='avaliacoes',
            avaliacao=avaliacao,
            questoes=questoes,
            aluno=aluno,
        ))

    def post(self, request, pk):
        from apps.avaliacao.models import TipoQuestao
        from apps.avaliacao.services import avaliacao_service
        avaliacao, aluno = self._get_aluno_e_avaliacao(request, pk)

        if avaliacao_service.ja_respondeu(avaliacao, aluno):
            return redirect('aluno:portal_avaliacao_resultado', pk=pk)

        _UNICO = (TipoQuestao.MULTIPLA_ESCOLHA, TipoQuestao.VERDADEIRO_FALSO)
        respostas = {}
        for questao in avaliacao.questoes.all():
            key = f'q_{questao.pk}'
            if questao.tipo in _UNICO:
                respostas[str(questao.pk)] = {'opcao': request.POST.get(key)}
            elif questao.tipo == TipoQuestao.MULTIPLAS_RESPOSTAS:
                respostas[str(questao.pk)] = {'opcoes': request.POST.getlist(key)}
            else:
                respostas[str(questao.pk)] = {'texto': request.POST.get(key, '')}

        avaliacao_service.submeter_respostas(avaliacao, aluno, respostas)
        messages.success(request, 'Avaliação enviada com sucesso.')
        return redirect('aluno:portal_avaliacao_resultado', pk=pk)


class ResultadoAvaliacaoView(_AlunoMixin, View):
    template_name = 'aluno/portal_avaliacao_resultado.html'

    def get(self, request, pk):
        from apps.avaliacao.models import Avaliacao, ModalidadeAvaliacao, NotaAluno, RespostaAluno
        from django.core.exceptions import PermissionDenied

        avaliacao = get_object_or_404(
            Avaliacao,
            pk=pk,
            escola=request.escola,
            modalidade=ModalidadeAvaliacao.ONLINE,
        )
        try:
            aluno = request.user.aluno
        except Exception:
            raise PermissionDenied
        if not aluno.matriculas.filter(ativo=True, turma=avaliacao.turma).exists():
            raise PermissionDenied

        respostas_map = {
            r.questao_id: r
            for r in RespostaAluno.objects.filter(
                questao__avaliacao=avaliacao, aluno=aluno,
            ).select_related('questao', 'opcao_escolhida')
        }

        try:
            nota_obj = NotaAluno.objects.get(avaliacao=avaliacao, aluno=aluno)
        except NotaAluno.DoesNotExist:
            nota_obj = None

        questoes_com_resposta = [
            {'questao': q, 'resposta': respostas_map.get(q.pk)}
            for q in avaliacao.questoes.prefetch_related('opcoes').all()
        ]

        return render(request, self.template_name, self._ctx(
            request,
            active_nav='avaliacoes',
            avaliacao=avaliacao,
            aluno=aluno,
            nota_obj=nota_obj,
            questoes_com_resposta=questoes_com_resposta if avaliacao.exibir_gabarito_ao_finalizar else [],
        ))


class BoletimAlunoView(_AlunoMixin, View):
    template_name = 'aluno/portal_boletim.html'

    def get(self, request):
        from collections import defaultdict
        from apps.boletim.models import ResultadoPeriodo, ResultadoAnual
        from apps.ano_letivo.models import PeriodoLetivo, TipoPeriodo

        try:
            aluno = request.user.aluno
        except Exception:
            aluno = None

        ano_letivo = periodos = None
        linhas = []

        if aluno:
            matricula = aluno.matriculas.filter(ativo=True).select_related('ano_letivo').first()
            if matricula:
                ano_letivo = matricula.ano_letivo
                periodos = list(
                    PeriodoLetivo.objects
                    .filter(ano_letivo=ano_letivo, tipo=TipoPeriodo.LETIVO)
                    .order_by('numero')
                )
                resultados = (
                    ResultadoPeriodo.objects
                    .filter(aluno=aluno, ano_letivo=ano_letivo)
                    .select_related('materia', 'periodo_letivo')
                )
                matriz    = defaultdict(dict)
                mat_objs  = {}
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
            active_nav='boletim',
            aluno=aluno,
            ano_letivo=ano_letivo,
            periodos=periodos or [],
            linhas=linhas,
        ))


class FrequenciaAlunoView(_AlunoMixin, View):
    template_name = 'aluno/portal_frequencia.html'

    def get(self, request):
        from collections import defaultdict
        from apps.frequencia.models import PresencaAluno
        from apps.boletim.models import ResultadoPeriodo
        from apps.ano_letivo.models import PeriodoLetivo, TipoPeriodo

        try:
            aluno = request.user.aluno
        except Exception:
            aluno = None

        ano_letivo = periodos = None
        por_materia    = []
        faltas_recentes = []

        if aluno:
            matricula = aluno.matriculas.filter(ativo=True).select_related('ano_letivo').first()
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
            active_nav='frequencia',
            aluno=aluno,
            ano_letivo=ano_letivo,
            periodos=periodos or [],
            por_materia=por_materia,
            faltas_recentes=faltas_recentes,
        ))


class PerfilAlunoView(_AlunoMixin, View):
    template_name = 'aluno/portal_perfil.html'

    def get(self, request):
        try:
            aluno = request.user.aluno
        except Exception:
            aluno = None

        matricula_ativa = (
            aluno.matriculas
            .filter(ativo=True)
            .select_related('turma__serie', 'ano_letivo')
            .first()
        ) if aluno else None

        return render(request, self.template_name, self._ctx(
            request,
            active_nav='perfil',
            aluno=aluno,
            matricula_ativa=matricula_ativa,
        ))
