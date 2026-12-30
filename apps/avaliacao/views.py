from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from .forms import AvaliacaoForm, OpcaoRespostaForm, QuestaoForm
from .models import Avaliacao, NotaAluno, OpcaoResposta, Questao
from .services import avaliacao_service


class _LeituraMixin:
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        papel = getattr(request, 'papel', None)
        if papel is None or papel.tipo not in ('DIRETOR', 'FUNCIONARIO', 'PROFESSOR'):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def _ctx(self, request, **extra):
        return {'usuario': request.user, 'escola': request.escola, 'papel': request.papel, **extra}


class _EscritaMixin:
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        papel = getattr(request, 'papel', None)
        if papel is None or papel.tipo not in ('DIRETOR', 'FUNCIONARIO', 'PROFESSOR'):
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


def _media_ponderada(notas_aluno, avaliacoes):
    """Σ(nota × peso) / Σ(peso) excluindo RECUPERACAO e ATIVIDADE."""
    total_peso = Decimal(0)
    total_pont = Decimal(0)
    for av in avaliacoes:
        if av.tipo in ('RECUPERACAO', 'ATIVIDADE'):
            continue
        n = notas_aluno.get(av.id)
        if n and not n.ausente and n.nota is not None:
            total_pont += n.nota * av.peso
            total_peso += av.peso
    if not total_peso:
        return None
    return (total_pont / total_peso).quantize(Decimal('0.01'))


def _turma_ids_professor(papel):
    try:
        from apps.turma.models import ProfessorMateriaTurma
        return list(
            ProfessorMateriaTurma.objects
            .filter(professor=papel.perfil_professor, ativo=True)
            .values_list('turma_id', flat=True)
        )
    except Exception:
        return []


def _get_perfil_professor(papel):
    try:
        return papel.perfil_professor
    except Exception:
        return None


def _filtrar_por_professor(qs, papel):
    if papel.tipo == 'PROFESSOR':
        qs = qs.filter(professor=_get_perfil_professor(papel))
    return qs


class ListarAvaliacoesView(_LeituraMixin, View):
    template_name = 'avaliacao/lista.html'

    def get(self, request):
        escola = request.escola
        qs = (
            Avaliacao.objects
            .filter(escola=escola)
            .select_related('turma', 'materia', 'ano_letivo', 'periodo_letivo')
            .order_by('-data_aplicacao', '-criado_em')
        )

        qs = _filtrar_por_professor(qs, request.papel)

        turma_id = request.GET.get('turma', '')
        tipo     = request.GET.get('tipo', '')
        if turma_id:
            qs = qs.filter(turma_id=turma_id)
        if tipo:
            qs = qs.filter(tipo=tipo)

        from apps.turma.models import Turma
        from .models import TipoAvaliacao
        if request.papel.tipo == 'PROFESSOR':
            turma_ids = _turma_ids_professor(request.papel)
            turmas = Turma.objects.filter(pk__in=turma_ids).order_by('nome')
        else:
            turmas = Turma.objects.filter(escola=escola, ativo=True).order_by('nome')

        return render(request, self.template_name, self._ctx(
            request,
            avaliacoes=qs,
            turmas=turmas,
            tipo_choices=TipoAvaliacao.choices,
            filtros={'turma': turma_id, 'tipo': tipo},
        ))


class CriarAvaliacaoView(_EscritaMixin, View):
    template_name = 'avaliacao/form_avaliacao.html'

    def _turma_ids(self, request):
        return _turma_ids_professor(request.papel) if request.papel.tipo == 'PROFESSOR' else None

    def _materia_ids(self, request, turma_ids):
        if request.papel.tipo != 'PROFESSOR':
            return None
        perfil = _get_perfil_professor(request.papel)
        if not perfil:
            return []
        from apps.turma.models import ProfessorMateriaTurma
        qs = ProfessorMateriaTurma.objects.filter(professor=perfil, ativo=True)
        if turma_ids is not None:
            qs = qs.filter(turma_id__in=turma_ids)
        return list(qs.values_list('materia_id', flat=True).distinct())

    def get(self, request):
        import json
        from apps.turma.models import ProfessorMateriaTurma
        from apps.ano_letivo.models import AnoLetivo

        ano_letivo_ativo = AnoLetivo.objects.filter(
            escola=request.escola, status='EM_ANDAMENTO'
        ).first()

        turma_ids  = self._turma_ids(request)
        materia_ids = self._materia_ids(request, turma_ids)

        vmts_qs = (
            ProfessorMateriaTurma.objects
            .filter(ano_letivo=ano_letivo_ativo, turma__escola=request.escola, ativo=True)
            .select_related('professor__papel__vinculo__usuario', 'materia')
            .order_by('professor__papel__vinculo__usuario__nome')
        ) if ano_letivo_ativo else ProfessorMateriaTurma.objects.none()
        if turma_ids is not None:
            vmts_qs = vmts_qs.filter(turma_id__in=turma_ids)

        professores_por_materia: dict = {}
        seen: dict = {}
        for vmt in vmts_qs:
            mid = str(vmt.materia_id)
            pid = vmt.professor_id
            professores_por_materia.setdefault(mid, [])
            seen.setdefault(mid, set())
            if pid not in seen[mid]:
                seen[mid].add(pid)
                professores_por_materia[mid].append({
                    'id': pid,
                    'nome': vmt.professor.usuario.nome,
                })

        professor_inicial = _get_perfil_professor(request.papel) if request.papel.tipo == 'PROFESSOR' else None
        form = AvaliacaoForm(
            escola=request.escola,
            turma_ids=turma_ids,
            materia_ids=materia_ids,
            ano_letivo_ativo=ano_letivo_ativo,
            professor_inicial=professor_inicial,
        )
        return render(request, self.template_name, self._ctx(
            request,
            form=form,
            editando=False,
            professores_por_materia_json=json.dumps(professores_por_materia, ensure_ascii=False),
        ))

    def post(self, request):
        turma_ids = self._turma_ids(request)
        form = AvaliacaoForm(request.POST, escola=request.escola, turma_ids=turma_ids,
                             materia_ids=self._materia_ids(request, turma_ids))
        if form.is_valid():
            cd = form.cleaned_data
            professor = cd.get('professor')
            if request.papel.tipo == 'PROFESSOR':
                try:
                    professor = request.papel.perfil_professor
                except Exception:
                    professor = None
            avaliacao = avaliacao_service.criar(request.escola, {
                'turma':          cd['turma'],
                'materia':        cd['materia'],
                'professor':      professor,
                'ano_letivo':     cd['ano_letivo'],
                'periodo_letivo': cd.get('periodo_letivo'),
                'titulo':         cd['titulo'],
                'tipo':           cd['tipo'],
                'modalidade':     cd['modalidade'],
                'data_aplicacao': cd.get('data_aplicacao'),
                'nota_maxima':    cd['nota_maxima'],
                'peso':           cd['peso'],
            })
            messages.success(request, 'Avaliação criada com sucesso.')
            return redirect('avaliacao:detalhe', pk=avaliacao.pk)
        return render(request, self.template_name, self._ctx(request, form=form, editando=False))


class DetalheAvaliacaoView(_LeituraMixin, View):
    template_name = 'avaliacao/detalhe.html'

    def get(self, request, pk):
        qs = _filtrar_por_professor(
            Avaliacao.objects.select_related(
                'turma', 'materia', 'ano_letivo', 'periodo_letivo', 'professor__papel__vinculo__usuario',
            ).prefetch_related('questoes__opcoes').filter(escola=request.escola),
            request.papel,
        )
        avaliacao = get_object_or_404(qs, pk=pk)
        questao_form = QuestaoForm()
        opcao_form   = OpcaoRespostaForm()

        from apps.aluno.models import MatriculaTurma
        matriculas = (
            MatriculaTurma.objects
            .filter(turma=avaliacao.turma, ano_letivo=avaliacao.ano_letivo, ativo=True)
            .select_related('aluno')
            .order_by('aluno__nome_completo')
        )
        notas      = {n.aluno_id: n for n in avaliacao.notas.select_related('aluno')}
        notas_list = [(mat, notas.get(mat.aluno_id)) for mat in matriculas]

        from .forms import TIPOS_COM_OPCOES
        return render(request, self.template_name, self._ctx(
            request,
            avaliacao=avaliacao,
            questao_form=questao_form,
            opcao_form=opcao_form,
            notas_list=notas_list,
            tipos_com_opcoes=TIPOS_COM_OPCOES,
        ))


class EditarAvaliacaoView(_EscritaMixin, View):
    template_name = 'avaliacao/form_avaliacao.html'

    def _get(self, request, pk):
        qs = Avaliacao.objects.filter(escola=request.escola)
        qs = _filtrar_por_professor(qs, request.papel)
        return get_object_or_404(qs, pk=pk)

    def _turma_ids(self, request):
        return _turma_ids_professor(request.papel) if request.papel.tipo == 'PROFESSOR' else None

    def get(self, request, pk):
        avaliacao = self._get(request, pk)
        form = AvaliacaoForm(escola=request.escola, instance=avaliacao, turma_ids=self._turma_ids(request))
        return render(request, self.template_name, self._ctx(
            request, form=form, editando=True, avaliacao=avaliacao,
        ))

    def post(self, request, pk):
        avaliacao = self._get(request, pk)
        form = AvaliacaoForm(request.POST, escola=request.escola, turma_ids=self._turma_ids(request))
        if form.is_valid():
            cd = form.cleaned_data
            professor = cd.get('professor')
            if request.papel.tipo == 'PROFESSOR':
                try:
                    professor = request.papel.perfil_professor
                except Exception:
                    professor = None
            avaliacao_service.editar(avaliacao, {
                'turma':          cd['turma'],
                'materia':        cd['materia'],
                'professor':      professor,
                'ano_letivo':     cd['ano_letivo'],
                'periodo_letivo': cd.get('periodo_letivo'),
                'titulo':         cd['titulo'],
                'tipo':           cd['tipo'],
                'modalidade':     cd['modalidade'],
                'data_aplicacao': cd.get('data_aplicacao'),
                'nota_maxima':    cd['nota_maxima'],
                'peso':           cd['peso'],
            })
            messages.success(request, 'Avaliação atualizada.')
            return redirect('avaliacao:detalhe', pk=avaliacao.pk)
        return render(request, self.template_name, self._ctx(
            request, form=form, editando=True, avaliacao=avaliacao,
        ))


class PublicarView(_EscritaMixin, View):
    def post(self, request, pk):
        qs = Avaliacao.objects.filter(escola=request.escola)
        qs = _filtrar_por_professor(qs, request.papel)
        avaliacao = get_object_or_404(qs, pk=pk)
        avaliacao_service.publicar(avaliacao)
        messages.success(request, 'Avaliação publicada.')
        return redirect('avaliacao:detalhe', pk=pk)


class DespublicarView(_EscritaMixin, View):
    def post(self, request, pk):
        qs = Avaliacao.objects.filter(escola=request.escola)
        qs = _filtrar_por_professor(qs, request.papel)
        avaliacao = get_object_or_404(qs, pk=pk)
        avaliacao_service.despublicar(avaliacao)
        messages.success(request, 'Avaliação despublicada.')
        return redirect('avaliacao:detalhe', pk=pk)


class EncerrarView(_EscritaMixin, View):
    def post(self, request, pk):
        qs = Avaliacao.objects.filter(escola=request.escola)
        qs = _filtrar_por_professor(qs, request.papel)
        avaliacao = get_object_or_404(qs, pk=pk)
        avaliacao_service.encerrar(avaliacao)
        messages.success(request, 'Avaliação encerrada.')
        return redirect('avaliacao:detalhe', pk=pk)


class AdicionarQuestaoView(_EscritaMixin, View):
    def post(self, request, pk):
        qs = Avaliacao.objects.filter(escola=request.escola)
        qs = _filtrar_por_professor(qs, request.papel)
        avaliacao = get_object_or_404(qs, pk=pk)
        if avaliacao.status != 'RASCUNHO':
            messages.error(request, 'Questões só podem ser adicionadas enquanto a avaliação está em rascunho.')
            return redirect('avaliacao:detalhe', pk=pk)
        form = QuestaoForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                avaliacao_service.adicionar_questao(avaliacao, form.cleaned_data)
                messages.success(request, 'Questão adicionada.')
            except Exception as exc:
                messages.error(request, f'Erro ao adicionar questão: {exc}')
        else:
            erros = '; '.join(
                f'{f}: {e[0]}' for f, e in form.errors.items()
            )
            messages.error(request, f'Dados inválidos — {erros}')
        return redirect('avaliacao:detalhe', pk=pk)


class RemoverQuestaoView(_EscritaMixin, View):
    def post(self, request, pk, questao_pk):
        qs = Avaliacao.objects.filter(escola=request.escola)
        qs = _filtrar_por_professor(qs, request.papel)
        avaliacao = get_object_or_404(qs, pk=pk)
        if avaliacao.status != 'RASCUNHO':
            messages.error(request, 'Questões só podem ser removidas enquanto a avaliação está em rascunho.')
            return redirect('avaliacao:detalhe', pk=pk)
        questao   = get_object_or_404(Questao, pk=questao_pk, avaliacao=avaliacao)
        numero    = questao.numero
        avaliacao_service.remover_questao(questao)
        messages.success(request, f'Questão {numero} removida.')
        return redirect('avaliacao:detalhe', pk=pk)


class AdicionarOpcaoView(_EscritaMixin, View):
    def post(self, request, pk, questao_pk):
        qs = Avaliacao.objects.filter(escola=request.escola)
        qs = _filtrar_por_professor(qs, request.papel)
        avaliacao = get_object_or_404(qs, pk=pk)
        if avaliacao.status != 'RASCUNHO':
            messages.error(request, 'Opções só podem ser modificadas enquanto a avaliação está em rascunho.')
            return redirect('avaliacao:detalhe', pk=pk)
        questao   = get_object_or_404(Questao, pk=questao_pk, avaliacao=avaliacao)
        form = OpcaoRespostaForm(request.POST)
        if form.is_valid():
            try:
                avaliacao_service.adicionar_opcao(questao, form.cleaned_data)
                messages.success(request, 'Opção adicionada.')
            except Exception as exc:
                messages.error(request, f'Erro ao adicionar opção: {exc}')
        else:
            messages.error(request, 'Dados da opção inválidos.')
        return redirect('avaliacao:detalhe', pk=pk)


class RemoverOpcaoView(_EscritaMixin, View):
    def post(self, request, pk, questao_pk, opcao_pk):
        qs = Avaliacao.objects.filter(escola=request.escola)
        qs = _filtrar_por_professor(qs, request.papel)
        avaliacao = get_object_or_404(qs, pk=pk)
        if avaliacao.status != 'RASCUNHO':
            messages.error(request, 'Opções só podem ser modificadas enquanto a avaliação está em rascunho.')
            return redirect('avaliacao:detalhe', pk=pk)
        questao   = get_object_or_404(Questao, pk=questao_pk, avaliacao=avaliacao)
        opcao     = get_object_or_404(OpcaoResposta, pk=opcao_pk, questao=questao)
        letra     = opcao.letra
        avaliacao_service.remover_opcao(opcao)
        messages.success(request, f'Opção {letra} removida.')
        return redirect('avaliacao:detalhe', pk=pk)


class MarcarCorretaView(_EscritaMixin, View):
    def post(self, request, pk, questao_pk, opcao_pk):
        qs = Avaliacao.objects.filter(escola=request.escola)
        qs = _filtrar_por_professor(qs, request.papel)
        avaliacao = get_object_or_404(qs, pk=pk)
        if avaliacao.status != 'RASCUNHO':
            messages.error(request, 'O gabarito só pode ser alterado enquanto a avaliação está em rascunho.')
            return redirect('avaliacao:detalhe', pk=pk)
        questao   = get_object_or_404(Questao, pk=questao_pk, avaliacao=avaliacao)
        opcao     = get_object_or_404(OpcaoResposta, pk=opcao_pk, questao=questao)

        if questao.tipo in ('MULTIPLA_ESCOLHA', 'VERDADEIRO_FALSO'):
            questao.opcoes.all().update(correta=False)
            opcao.correta = True
            opcao.save(update_fields=['correta'])
            messages.success(request, f'Opção {opcao.letra} marcada como correta.')
        elif questao.tipo == 'MULTIPLAS_RESPOSTAS':
            opcao.correta = not opcao.correta
            opcao.save(update_fields=['correta'])
            acao = 'marcada' if opcao.correta else 'desmarcada'
            messages.success(request, f'Opção {opcao.letra} {acao} como correta.')

        return redirect('avaliacao:detalhe', pk=pk)


class ExportarNotasCSVView(_LeituraMixin, View):
    def get(self, request, pk):
        import csv

        avaliacao = get_object_or_404(
            _filtrar_por_professor(
                Avaliacao.objects.select_related('turma', 'materia', 'ano_letivo')
                .filter(escola=request.escola),
                request.papel,
            ),
            pk=pk,
        )

        from apps.aluno.models import MatriculaTurma
        matriculas = (
            MatriculaTurma.objects
            .filter(turma=avaliacao.turma, ano_letivo=avaliacao.ano_letivo, ativo=True)
            .select_related('aluno')
            .order_by('aluno__nome_completo')
        )
        notas = {n.aluno_id: n for n in avaliacao.notas.all()}

        response = HttpResponse(content_type='text/csv; charset=utf-8')
        slug = avaliacao.titulo[:40].replace(' ', '_').lower()
        response['Content-Disposition'] = f'attachment; filename="notas_{slug}.csv"'
        response.write('﻿')  # BOM — compatibilidade com Excel

        writer = csv.writer(response, delimiter=';')
        writer.writerow(['Nome', 'Matrícula', 'Nota', f'Nota Máxima', 'Situação', 'Observação'])

        for mat in matriculas:
            nota_obj = notas.get(mat.aluno_id)
            if nota_obj is None:
                nota_str, situacao, obs = '', 'Sem nota', ''
            elif nota_obj.ausente:
                nota_str, situacao, obs = '', 'Ausente', nota_obj.observacao
            else:
                nota_str = str(nota_obj.nota).replace('.', ',') if nota_obj.nota is not None else ''
                situacao, obs = 'Presente', nota_obj.observacao

            writer.writerow([
                mat.aluno.nome_completo,
                mat.aluno.matricula,
                nota_str,
                str(avaliacao.nota_maxima).replace('.', ','),
                situacao,
                obs,
            ])

        return response


class ExportarPdfView(_LeituraMixin, View):
    def get(self, request, pk):
        from .services.pdf_service import gerar_pdf_avaliacao

        qs = Avaliacao.objects.filter(escola=request.escola)
        qs = _filtrar_por_professor(qs, request.papel)
        avaliacao = get_object_or_404(
            qs.select_related(
                'turma', 'materia', 'ano_letivo', 'periodo_letivo',
                'professor__papel__vinculo__usuario', 'escola',
            ).prefetch_related('questoes__opcoes'),
            pk=pk,
        )

        try:
            pdf = gerar_pdf_avaliacao(avaliacao, request.escola)
        except Exception as exc:
            return HttpResponse(f'Erro ao gerar PDF: {exc}', status=500)

        nome = avaliacao.titulo[:50].replace(' ', '-').lower()
        response = HttpResponse(pdf, content_type='application/pdf')
        response['Content-Disposition'] = f'inline; filename="avaliacao-{nome}.pdf"'
        return response


class LancarNotaAlunoView(_EscritaMixin, View):
    def post(self, request, pk, aluno_pk):
        qs = _filtrar_por_professor(Avaliacao.objects.filter(escola=request.escola), request.papel)
        avaliacao = get_object_or_404(qs, pk=pk)
        from apps.aluno.models import Aluno
        aluno    = get_object_or_404(Aluno, pk=aluno_pk)
        ausente  = bool(request.POST.get('ausente'))
        raw_nota = request.POST.get('nota', '').strip()
        obs      = request.POST.get('observacao', '').strip()

        if ausente:
            avaliacao_service.lancar_nota_manual(avaliacao, aluno, nota=None, ausente=True, observacao=obs)
        elif raw_nota:
            try:
                nota = Decimal(raw_nota.replace(',', '.'))
                nota = max(Decimal('0'), min(nota, avaliacao.nota_maxima))
                avaliacao_service.lancar_nota_manual(avaliacao, aluno, nota=nota, ausente=False, observacao=obs)
            except InvalidOperation:
                messages.error(request, 'Nota inválida.')
        return redirect('avaliacao:detalhe', pk=pk)


class LancarNotasView(_LeituraMixin, View):
    """
    View consolidada de bimestre: exibe todas as avaliações da mesma
    turma+matéria+período em uma matriz de notas por aluno,
    com média parcial e situação do período.
    POST dispara o recálculo de ResultadoPeriodo via boletim_service.
    """
    template_name = 'avaliacao/bimestre.html'

    def _get_avaliacao(self, request, pk):
        qs = _filtrar_por_professor(
            Avaliacao.objects.filter(escola=request.escola),
            request.papel,
        )
        return get_object_or_404(qs, pk=pk)

    def get(self, request, pk):
        avaliacao = self._get_avaliacao(request, pk)

        avaliacoes = list(
            Avaliacao.objects
            .filter(
                escola=request.escola,
                turma=avaliacao.turma,
                materia=avaliacao.materia,
                ano_letivo=avaliacao.ano_letivo,
                periodo_letivo=avaliacao.periodo_letivo,
            )
            .order_by('tipo', 'data_aplicacao', 'pk')
        )

        from apps.aluno.models import MatriculaTurma
        matriculas = (
            MatriculaTurma.objects
            .filter(turma=avaliacao.turma, ano_letivo=avaliacao.ano_letivo, ativo=True)
            .select_related('aluno')
            .order_by('aluno__nome_completo')
        )

        notas_map = {}
        for n in NotaAluno.objects.filter(avaliacao__in=avaliacoes):
            notas_map.setdefault(n.aluno_id, {})[n.avaliacao_id] = n

        resultados_map = {}
        if avaliacao.periodo_letivo:
            from apps.boletim.models import ResultadoPeriodo
            for r in ResultadoPeriodo.objects.filter(
                materia=avaliacao.materia,
                periodo_letivo=avaliacao.periodo_letivo,
                aluno_id__in=[m.aluno_id for m in matriculas],
            ):
                resultados_map[r.aluno_id] = r

        from apps.configuracao.models import ConfiguracaoAcademica
        try:
            config = ConfiguracaoAcademica.objects.get(escola=request.escola)
            nota_minima  = config.nota_minima_aprovacao
            nota_maxima  = config.nota_maxima
        except ConfiguracaoAcademica.DoesNotExist:
            from decimal import Decimal as D
            nota_minima  = D('5.0')
            nota_maxima  = D('10.0')

        avaliacoes_rec   = [av for av in avaliacoes if av.tipo == 'RECUPERACAO']
        avaliacoes_reg   = [av for av in avaliacoes if av.tipo != 'ATIVIDADE']
        avaliacoes_ativ  = [av for av in avaliacoes if av.tipo == 'ATIVIDADE']

        aluno_rows = []
        for mat in matriculas:
            notas_aluno = notas_map.get(mat.aluno_id, {})
            media = _media_ponderada(notas_aluno, avaliacoes)
            nota_rec = None
            for av in avaliacoes_rec:
                n = notas_aluno.get(av.id)
                if n and not n.ausente and n.nota is not None:
                    if nota_rec is None or n.nota > nota_rec:
                        nota_rec = n.nota
            # Média final = média ponderada + bônus de atividades (apenas se houver atividades)
            media_final = None
            if avaliacoes_ativ and media is not None:
                bonus = sum(
                    notas_aluno[av.id].nota
                    for av in avaliacoes_ativ
                    if av.id in notas_aluno
                    and not notas_aluno[av.id].ausente
                    and notas_aluno[av.id].nota is not None
                )
                raw = media + Decimal(str(bonus))
                media_final = (min(raw, nota_maxima)).quantize(Decimal('0.01'))

            aluno_rows.append({
                'mat': mat,
                'notas_cols_reg':  [(av, notas_aluno.get(av.id)) for av in avaliacoes_reg],
                'notas_cols_ativ': [(av, notas_aluno.get(av.id)) for av in avaliacoes_ativ],
                'resultado': resultados_map.get(mat.aluno_id),
                'media': media,
                'media_final': media_final,
                'nota_rec': nota_rec,
            })

        return render(request, self.template_name, self._ctx(
            request,
            avaliacao=avaliacao,
            avaliacoes_reg=avaliacoes_reg,
            avaliacoes_ativ=avaliacoes_ativ,
            aluno_rows=aluno_rows,
            nota_minima=nota_minima,
        ))

    def post(self, request, pk):
        avaliacao = self._get_avaliacao(request, pk)
        if not avaliacao.periodo_letivo:
            messages.error(request, 'Avaliação sem período letivo — recálculo indisponível.')
            return redirect('avaliacao:lancar_notas', pk=pk)

        from apps.aluno.models import MatriculaTurma
        from apps.boletim.services import boletim_service

        matriculas = (
            MatriculaTurma.objects
            .filter(turma=avaliacao.turma, ano_letivo=avaliacao.ano_letivo, ativo=True)
            .select_related('aluno')
        )
        count = 0
        for mat in matriculas:
            boletim_service.calcular_periodo(mat.aluno, avaliacao.materia, avaliacao.periodo_letivo)
            count += 1

        messages.success(request, f'Bimestre recalculado para {count} aluno(s).')
        return redirect('avaliacao:lancar_notas', pk=pk)
