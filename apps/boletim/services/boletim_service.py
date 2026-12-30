from decimal import Decimal

from django.db import transaction


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_config(escola):
    from apps.configuracao.models import ConfiguracaoAcademica
    try:
        return ConfiguracaoAcademica.objects.get(escola=escola)
    except ConfiguracaoAcademica.DoesNotExist:
        return None


def _media(notas_qs, tipo_calculo):
    """Weighted or simple average from a NotaAluno queryset."""
    notas = list(notas_qs.select_related('avaliacao'))
    if not notas:
        return None
    if tipo_calculo == 'PONDERADA':
        total_peso = sum(n.avaliacao.peso for n in notas)
        if not total_peso:
            return Decimal('0')
        return sum(n.nota * n.avaliacao.peso for n in notas) / total_peso
    total = sum(n.nota for n in notas)
    return total / len(notas)


# ---------------------------------------------------------------------------
# calcular_periodo
# ---------------------------------------------------------------------------

@transaction.atomic
def calcular_periodo(aluno, materia, periodo_letivo):
    """
    Recalculates ResultadoPeriodo for one aluno/materia/period.

    Lógica em duas etapas:
      1. media_parcial  — média das avaliações normais (PROVA, TRABALHO, SEMINARIO, ATIVIDADE)
      2. media_periodo  — média final após aplicar recuperação (se necessário)

    Tipos de recuperação (ConfiguracaoAcademica.tipo_recuperacao):
      SUBSTITUICAO — media_periodo = max(media_parcial, nota_recuperacao)
      COMPOSICAO   — media_periodo = (media_parcial + nota_recuperacao) / 2
    """
    from apps.avaliacao.models import Avaliacao, NotaAluno
    from apps.aluno.models import MatriculaTurma
    from apps.boletim.models import ResultadoPeriodo, SituacaoPeriodo

    ano_letivo = periodo_letivo.ano_letivo

    matricula = (
        MatriculaTurma.objects
        .filter(aluno=aluno, ano_letivo=ano_letivo, ativo=True)
        .select_related('turma__escola')
        .first()
    )
    if not matricula:
        return None

    escola = matricula.turma.escola
    config = _get_config(escola)
    nota_minima      = config.nota_minima_aprovacao    if config else Decimal('5.0')
    nota_minima_rec  = config.nota_minima_recuperacao  if config else Decimal('3.0')
    exige_rec        = config.exige_recuperacao        if config else True
    tipo_calculo     = config.tipo_calculo_media       if config else 'SIMPLES'
    tipo_rec         = config.tipo_recuperacao         if config else 'SUBSTITUICAO'

    from apps.configuracao.models import ConfiguracaoFrequencia
    try:
        cfg_freq    = ConfiguracaoFrequencia.objects.get(escola=escola)
        freq_minima = cfg_freq.percentual_minimo_frequencia
    except ConfiguracaoFrequencia.DoesNotExist:
        freq_minima = Decimal('75.0')

    # Separar avaliações normais das de recuperação
    todas_avaliacoes = Avaliacao.objects.filter(
        turma=matricula.turma,
        materia=materia,
        periodo_letivo=periodo_letivo,
    )
    avaliacoes_normais = todas_avaliacoes.exclude(tipo='RECUPERACAO')
    avaliacoes_rec     = todas_avaliacoes.filter(tipo='RECUPERACAO')

    # Etapa 1 — média parcial (sem recuperação)
    notas_normais_qs = (
        NotaAluno.objects
        .filter(avaliacao__in=avaliacoes_normais, aluno=aluno, ausente=False)
        .exclude(nota__isnull=True)
        .select_related('avaliacao')
    )
    media_parcial = _media(notas_normais_qs, tipo_calculo)

    # Frequência
    try:
        from apps.frequencia.services import frequencia_service
        frequencia_calc = frequencia_service.calcular_percentual(aluno, materia, periodo_letivo)
    except Exception:
        frequencia_calc = Decimal('100.00')

    freq_reprovado = frequencia_calc < freq_minima

    # Etapa 2 — situação e média final
    if media_parcial is None:
        situacao     = SituacaoPeriodo.EM_CURSO
        media_periodo = None

    elif freq_reprovado:
        situacao      = SituacaoPeriodo.REPROVADO
        media_periodo = media_parcial

    elif media_parcial >= nota_minima:
        situacao      = SituacaoPeriodo.APROVADO
        media_periodo = media_parcial

    elif exige_rec and media_parcial >= nota_minima_rec:
        # Zona de recuperação — verificar se nota de recuperação já foi lançada
        notas_rec_qs = (
            NotaAluno.objects
            .filter(avaliacao__in=avaliacoes_rec, aluno=aluno, ausente=False)
            .exclude(nota__isnull=True)
            .order_by('-nota')
        )
        if not notas_rec_qs.exists():
            # Recuperação pendente
            situacao      = SituacaoPeriodo.RECUPERACAO
            media_periodo = media_parcial
        else:
            nota_rec = notas_rec_qs.first().nota
            if tipo_rec == 'SUBSTITUICAO':
                media_periodo = max(media_parcial, nota_rec)
            else:  # COMPOSICAO
                media_periodo = (media_parcial + nota_rec) / 2

            situacao = (
                SituacaoPeriodo.APROVADO
                if media_periodo >= nota_minima
                else SituacaoPeriodo.REPROVADO
            )

    else:
        situacao      = SituacaoPeriodo.REPROVADO
        media_periodo = media_parcial

    resultado, _ = ResultadoPeriodo.objects.update_or_create(
        aluno=aluno, materia=materia, periodo_letivo=periodo_letivo,
        defaults={
            'ano_letivo':            ano_letivo,
            'media_parcial':         media_parcial,
            'media_periodo':         media_periodo,
            'frequencia_percentual': frequencia_calc,
            'situacao_periodo':      situacao,
        },
    )
    return resultado


# ---------------------------------------------------------------------------
# calcular_periodo_turma  (batch for a whole turma)
# ---------------------------------------------------------------------------

@transaction.atomic
def calcular_periodo_turma(turma, periodo_letivo):
    """Recalculates ResultadoPeriodo for every active aluno in the turma."""
    from apps.aluno.models import MatriculaTurma
    from apps.materia.models import Materia

    matriculas = (
        MatriculaTurma.objects
        .filter(turma=turma, ano_letivo=periodo_letivo.ano_letivo, ativo=True)
        .select_related('aluno')
    )
    materias = Materia.objects.filter(escola=turma.escola, ativo=True)

    count = 0
    for mat in matriculas:
        for materia in materias:
            calcular_periodo(mat.aluno, materia, periodo_letivo)
            count += 1
    return count


# ---------------------------------------------------------------------------
# calcular_ano
# ---------------------------------------------------------------------------

@transaction.atomic
def calcular_ano(aluno, materia, ano_letivo):
    """Consolidates all periods into a ResultadoAnual."""
    from apps.boletim.models import ResultadoPeriodo, ResultadoAnual, SituacaoFinal

    escola = ano_letivo.escola
    config = _get_config(escola)
    nota_minima       = config.nota_minima_aprovacao       if config else Decimal('5.0')
    percentual_minimo = Decimal('75.0')  # M18 not implemented

    periodos = list(
        ResultadoPeriodo.objects
        .filter(aluno=aluno, materia=materia, ano_letivo=ano_letivo)
        .exclude(media_periodo__isnull=True)
    )
    if not periodos:
        return None

    media_anual  = sum(p.media_periodo for p in periodos) / len(periodos)
    freq_anual   = sum(p.frequencia_percentual for p in periodos) / len(periodos)

    if media_anual >= nota_minima and freq_anual >= percentual_minimo:
        situacao = SituacaoFinal.APROVADO
    else:
        situacao = SituacaoFinal.REPROVADO

    resultado, _ = ResultadoAnual.objects.update_or_create(
        aluno=aluno, materia=materia, ano_letivo=ano_letivo,
        defaults={
            'media_anual':      media_anual,
            'frequencia_anual': freq_anual,
            'situacao_final':   situacao,
        },
    )
    return resultado


# ---------------------------------------------------------------------------
# calcular_ano_turma  (batch)
# ---------------------------------------------------------------------------

@transaction.atomic
def calcular_ano_turma(turma, ano_letivo):
    """Calculates ResultadoAnual for every active aluno in the turma."""
    from apps.aluno.models import MatriculaTurma
    from apps.materia.models import Materia

    matriculas = (
        MatriculaTurma.objects
        .filter(turma=turma, ano_letivo=ano_letivo, ativo=True)
        .select_related('aluno')
    )
    materias = Materia.objects.filter(escola=turma.escola, ativo=True)

    count = 0
    for mat in matriculas:
        for materia in materias:
            calcular_ano(mat.aluno, materia, ano_letivo)
            count += 1
    return count


# ---------------------------------------------------------------------------
# aprovar_conselho
# ---------------------------------------------------------------------------

@transaction.atomic
def aprovar_conselho(resultado_anual, request=None):
    from apps.boletim.models import SituacaoFinal
    resultado_anual.situacao_final = SituacaoFinal.APROVADO_CONSELHO
    resultado_anual.save(update_fields=['situacao_final', 'calculado_em'])
    if request:
        from apps.auditoria.services import auditoria_service
        from apps.auditoria.models import AcaoAuditoria
        auditoria_service.registrar(
            request=request,
            acao=AcaoAuditoria.EDITAR,
            objeto=resultado_anual,
            descricao=f'Aprovação por conselho de classe: {resultado_anual.aluno.nome_completo} | {resultado_anual.materia.nome}',
        )
    return resultado_anual
