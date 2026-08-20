import logging
from datetime import date, timedelta
from decimal import Decimal
from math import floor

from django.db import transaction
from django.utils import timezone

from apps.financeiro.models import (
    CobrancaAluno,
    FormaPagamento,
    GatewayCobranca,
    RegistroPagamento,
    Renegociacao,
    StatusCobranca,
    TabelaMensalidade,
    TipoCobranca,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------

def _responsavel_financeiro(aluno):
    """Retorna o primeiro responsável ativo do aluno — usado apenas em Renegociacao."""
    vinculo = (
        aluno.responsaveis
        .filter(ativo=True)
        .select_related('responsavel')
        .first()
    )
    return vinculo.responsavel if vinculo else None


def _cfg_financeira(escola_id: int):
    from apps.configuracao.models import ConfiguracaoFinanceira
    try:
        return ConfiguracaoFinanceira.objects.get(escola_id=escola_id)
    except ConfiguracaoFinanceira.DoesNotExist:
        return None


def _tabela_mensalidade(escola, serie):
    """Resolve TabelaMensalidade: tenta serie específica, cai no padrão da escola."""
    tabela = TabelaMensalidade.objects.filter(escola=escola, serie=serie, ativo=True).first()
    if tabela is None:
        tabela = TabelaMensalidade.objects.filter(escola=escola, serie=None, ativo=True).first()
    return tabela


def _escola_da_cobranca(cobranca: CobrancaAluno) -> int:
    try:
        return cobranca.aluno.escola_id
    except Exception:
        return 0


def _registrar_auditoria(usuario, acao: str, detalhe: str):
    try:
        from apps.auditoria.services import auditoria_service
        from apps.auditoria.models import AcaoAuditoria
        auditoria_service.registrar(
            usuario=usuario,
            acao=AcaoAuditoria.CRIAR if 'CRIAR' in acao else AcaoAuditoria.EDITAR,
            objeto=None,
            descricao=detalhe,
        )
    except Exception:
        logger.info('auditoria: usuario=%s acao=%s detalhe=%s', getattr(usuario, 'pk', usuario), acao, detalhe)


def _notificar_vencimento(cobranca: CobrancaAluno):
    try:
        from apps.notificacao.services import notificacao_service
        destinatario = cobranca.criado_por
        if destinatario:
            notificacao_service.criar(
                destinatario=destinatario,
                titulo='Cobrança vencida',
                mensagem=(
                    f'A cobrança "{cobranca.descricao}" do aluno '
                    f'{cobranca.aluno.nome_completo} está vencida.'
                ),
                tipo='FINANCEIRO',
            )
    except Exception:
        logger.exception('_notificar_vencimento: falha ao notificar cobrança #%s', cobranca.pk)


# ---------------------------------------------------------------------------
# TabelaMensalidade
# ---------------------------------------------------------------------------

@transaction.atomic
def criar_tabela_mensalidade(escola, serie, valor_matricula, valor_mensalidade, ativo=True):
    if TabelaMensalidade.objects.filter(escola=escola, serie=serie).exists():
        raise ValueError(
            'Já existe uma tabela para esta combinação escola/série. Use editar_tabela_mensalidade.'
        )
    return TabelaMensalidade.objects.create(
        escola=escola,
        serie=serie,
        valor_matricula=Decimal(str(valor_matricula)),
        valor_mensalidade=Decimal(str(valor_mensalidade)),
        ativo=ativo,
    )


@transaction.atomic
def editar_tabela_mensalidade(tabela: TabelaMensalidade, valor_matricula, valor_mensalidade, ativo=True):
    tabela.valor_matricula   = Decimal(str(valor_matricula))
    tabela.valor_mensalidade = Decimal(str(valor_mensalidade))
    tabela.ativo             = ativo
    tabela.save(update_fields=['valor_matricula', 'valor_mensalidade', 'ativo'])
    return tabela


# ---------------------------------------------------------------------------
# Geração ao matricular (chamada por aluno_service)
# ---------------------------------------------------------------------------

@transaction.atomic
def gerar_ao_matricular(aluno, turma, ano_letivo, criado_por):
    """
    Gera MATRICULA (PENDENTE) + MENSALIDADE de todos os meses restantes (PREVISTA).
    Chamado internamente pelo aluno_service após criar MatriculaTurma.
    """
    escola  = turma.escola
    serie   = turma.serie
    tabela  = _tabela_mensalidade(escola, serie)
    cfg     = _cfg_financeira(escola.pk)
    dia_venc = cfg.dia_vencimento if cfg else 10

    if tabela is None:
        serie_nome = getattr(serie, 'nome', 'sem série')
        raise ValueError(
            f'Tabela de Mensalidade não configurada para "{serie_nome}". '
            'Acesse Financeiro → Tabela de Valores e cadastre os valores antes de matricular alunos.'
        )

    hoje   = date.today()
    dentro_periodo = _dentro_periodo_matricula(ano_letivo, hoje)

    # — Cobrança de matrícula —
    _criar_cobranca(
        aluno=aluno,
        tipo=TipoCobranca.MATRICULA,
        competencia=None,
        descricao=f'Matrícula {ano_letivo.ano}',
        valor=tabela.valor_matricula,
        vencimento=hoje + timedelta(days=7),
        status=StatusCobranca.PENDENTE,
        criado_por=criado_por,
    )

    # — Cobranças mensais —
    meses = _meses_a_gerar(ano_letivo, hoje, dentro_periodo)
    for mes_date in meses:
        venc = mes_date.replace(day=min(dia_venc, _ultimo_dia_do_mes(mes_date)))
        _criar_cobranca(
            aluno=aluno,
            tipo=TipoCobranca.MENSALIDADE,
            competencia=mes_date,
            descricao=f'Mensalidade {mes_date.strftime("%b/%Y")}',
            valor=tabela.valor_mensalidade,
            vencimento=venc,
            status=StatusCobranca.PREVISTA,
            criado_por=criado_por,
        )


def _dentro_periodo_matricula(ano_letivo, hoje: date) -> bool:
    inicio = ano_letivo.data_inicio_matriculas
    fim    = ano_letivo.data_fim_matriculas
    if inicio and fim:
        return inicio <= hoje <= fim
    return True  # sem período definido → trata como dentro


def _meses_a_gerar(ano_letivo, hoje: date, dentro_periodo: bool):
    """Retorna lista de dates (primeiro dia de cada mês) a gerar cobranças."""
    import calendar
    inicio_ano = ano_letivo.data_inicio
    fim_ano    = ano_letivo.data_fim

    if dentro_periodo:
        mes_inicial = date(inicio_ano.year, inicio_ano.month, 1)
    else:
        mes_inicial = date(hoje.year, hoje.month, 1)

    mes_final = date(fim_ano.year, fim_ano.month, 1)

    meses = []
    cur   = mes_inicial
    while cur <= mes_final:
        meses.append(cur)
        # avança um mês
        if cur.month == 12:
            cur = date(cur.year + 1, 1, 1)
        else:
            cur = date(cur.year, cur.month + 1, 1)
    return meses


def _ultimo_dia_do_mes(d: date) -> int:
    import calendar
    return calendar.monthrange(d.year, d.month)[1]


def _criar_cobranca(aluno, tipo, competencia, descricao, valor,
                    vencimento, status, criado_por, gateway=None):
    v = Decimal(str(valor))
    return CobrancaAluno.objects.create(
        aluno=aluno,
        tipo=tipo,
        competencia=competencia,
        descricao=descricao,
        valor_bruto=v,
        valor_liquido=v,
        valor_multa=Decimal('0'),
        valor_juros=Decimal('0'),
        valor_final=v,
        vencimento=vencimento,
        status=status,
        gateway=gateway or GatewayCobranca.MANUAL,
        criado_por=criado_por,
    )


# ---------------------------------------------------------------------------
# Cobrança avulsa
# ---------------------------------------------------------------------------

@transaction.atomic
def gerar_cobranca_avulsa(aluno, descricao, valor, vencimento, gateway, criado_por) -> CobrancaAluno:
    cobranca = _criar_cobranca(
        aluno=aluno,
        tipo=TipoCobranca.AVULSO,
        competencia=None,
        descricao=descricao,
        valor=valor,
        vencimento=vencimento,
        status=StatusCobranca.PENDENTE,
        gateway=gateway,
        criado_por=criado_por,
    )
    _registrar_auditoria(criado_por, 'CRIAR_COBRANCA', f'Cobrança avulsa #{cobranca.pk} para {aluno.nome_completo}')
    return cobranca


# ---------------------------------------------------------------------------
# Pagamento
# ---------------------------------------------------------------------------

@transaction.atomic
def registrar_pagamento(cobranca: CobrancaAluno, valor_pago, forma_pagamento,
                        registrado_por, observacao: str = '') -> RegistroPagamento:
    if cobranca.status == StatusCobranca.CANCELADO:
        raise ValueError('Não é possível registrar pagamento em cobrança cancelada.')
    if cobranca.status == StatusCobranca.PREVISTA:
        raise ValueError('Ative a cobrança antes de registrar pagamento.')

    valor = Decimal(str(valor_pago))
    if valor <= 0:
        raise ValueError('Valor do pagamento deve ser maior que zero.')

    registro = RegistroPagamento.objects.create(
        cobranca=cobranca,
        valor_pago=valor,
        pago_em=timezone.now(),
        forma_pagamento=forma_pagamento,
        registrado_por=registrado_por,
        observacao=(observacao or '').strip(),
    )

    if cobranca.quitada:
        cobranca.status = StatusCobranca.PAGO
        cobranca.save(update_fields=['status'])

    _registrar_auditoria(
        registrado_por, 'PAGAMENTO',
        f'Pagamento de R${valor} registrado na cobrança #{cobranca.pk}',
    )
    return registro


# ---------------------------------------------------------------------------
# Reemissão
# ---------------------------------------------------------------------------

@transaction.atomic
def reemitir(cobranca: CobrancaAluno, usuario) -> CobrancaAluno:
    if cobranca.status == StatusCobranca.PAGO:
        raise ValueError('Cobrança já está paga — não pode ser reemitida.')
    if cobranca.status == StatusCobranca.CANCELADO:
        raise ValueError('Cobrança já está cancelada.')

    cobranca.status = StatusCobranca.CANCELADO
    cobranca.save(update_fields=['status'])

    nova = CobrancaAluno.objects.create(
        aluno=cobranca.aluno,
        tipo=cobranca.tipo,
        competencia=cobranca.competencia,
        descricao=cobranca.descricao,
        valor_bruto=cobranca.valor_bruto,
        valor_liquido=cobranca.valor_liquido,
        valor_multa=Decimal('0'),
        valor_juros=Decimal('0'),
        valor_final=cobranca.valor_liquido,
        vencimento=cobranca.vencimento,
        status=StatusCobranca.PENDENTE,
        gateway=cobranca.gateway,
        reemissao_de=cobranca,
        criado_por=usuario,
    )
    _registrar_auditoria(
        usuario, 'REEMISSAO',
        f'Cobrança #{cobranca.pk} reemitida como #{nova.pk}',
    )
    return nova


# ---------------------------------------------------------------------------
# Cancelamento
# ---------------------------------------------------------------------------

@transaction.atomic
def cancelar(cobranca: CobrancaAluno, usuario) -> CobrancaAluno:
    if cobranca.status == StatusCobranca.CANCELADO:
        raise ValueError('Cobrança já está cancelada.')
    if cobranca.status == StatusCobranca.PAGO:
        raise ValueError('Cobrança paga não pode ser cancelada.')
    cobranca.status = StatusCobranca.CANCELADO
    cobranca.save(update_fields=['status'])
    _registrar_auditoria(usuario, 'CANCELAR_COBRANCA', f'Cobrança #{cobranca.pk} cancelada')
    return cobranca


# ---------------------------------------------------------------------------
# Renegociação
# ---------------------------------------------------------------------------

@transaction.atomic
def renegociar(cobrancas_originais, valor_negociado, motivo, aprovado_por) -> Renegociacao:
    cobrancas = list(cobrancas_originais)
    if not cobrancas:
        raise ValueError('Selecione ao menos uma cobrança para renegociar.')

    valor_original = sum(c.valor_final for c in cobrancas)
    desconto       = valor_original - Decimal(str(valor_negociado))

    aluno      = cobrancas[0].aluno
    responsavel = _responsavel_financeiro(aluno)
    escola     = aluno.escola

    for c in cobrancas:
        if c.status not in (StatusCobranca.PENDENTE, StatusCobranca.VENCIDO):
            raise ValueError(f'Cobrança #{c.pk} não está PENDENTE ou VENCIDA.')
        c.status = StatusCobranca.CANCELADO
        c.save(update_fields=['status'])

    neg = Renegociacao.objects.create(
        escola=escola,
        responsavel=responsavel,
        valor_original=valor_original,
        valor_negociado=Decimal(str(valor_negociado)),
        desconto_concedido=desconto,
        motivo=motivo,
        aprovado_por=aprovado_por,
    )
    neg.cobranças_originais.set(cobrancas)

    nova = _criar_cobranca(
        aluno=aluno,
        responsavel=responsavel,
        tipo=TipoCobranca.AVULSO,
        competencia=None,
        descricao=f'Renegociação #{neg.pk}',
        valor=valor_negociado,
        vencimento=date.today() + timedelta(days=10),
        status=StatusCobranca.PENDENTE,
        criado_por=aprovado_por,
    )
    neg.cobranças_geradas.add(nova)

    _registrar_auditoria(
        aprovado_por, 'RENEGOCIACAO',
        f'Renegociação #{neg.pk}: R${valor_original} → R${valor_negociado} (desconto R${desconto})',
    )
    return neg


# ---------------------------------------------------------------------------
# Reajuste de mensalidade
# ---------------------------------------------------------------------------

@transaction.atomic
def reajustar_mensalidade(escola, serie, novo_valor, a_partir_de: date, usuario) -> int:
    tabela = TabelaMensalidade.objects.filter(escola=escola, serie=serie, ativo=True).first()
    if tabela is None:
        raise ValueError('Tabela de mensalidade não encontrada para esta série.')

    tabela.valor_mensalidade = Decimal(str(novo_valor))
    tabela.save(update_fields=['valor_mensalidade'])

    qs = CobrancaAluno.objects.filter(
        aluno__escola=escola,
        tipo=TipoCobranca.MENSALIDADE,
        status=StatusCobranca.PREVISTA,
        competencia__gte=a_partir_de,
    )
    if serie is not None:
        qs = qs.filter(aluno__matriculas__turma__serie=serie)

    count = 0
    valor = Decimal(str(novo_valor))
    for c in qs:
        c.valor_bruto   = valor
        c.valor_liquido = valor
        c.valor_final   = valor + c.valor_multa + c.valor_juros
        c.save(update_fields=['valor_bruto', 'valor_liquido', 'valor_final'])
        count += 1

    _registrar_auditoria(
        usuario, 'REAJUSTE',
        f'Reajuste mensalidade série={getattr(serie, "nome", "padrão")}: '
        f'R${tabela.valor_mensalidade} a partir de {a_partir_de}. '
        f'{count} cobrança(s) PREVISTA(s) atualizada(s).',
    )
    return count


# ---------------------------------------------------------------------------
# Encerramento de matrícula — cancela cobranças futuras
# ---------------------------------------------------------------------------

@transaction.atomic
def cancelar_previstas_aluno(aluno) -> int:
    """
    Cancela todas as cobranças PREVISTA do aluno.
    Chamado ao transferir, evadir ou concluir — evita cobranças fantasma.
    """
    count = (
        CobrancaAluno.objects
        .filter(aluno=aluno, status=StatusCobranca.PREVISTA)
        .update(status=StatusCobranca.CANCELADO)
    )
    if count:
        logger.info(
            'cancelar_previstas_aluno: %d cobrança(s) PREVISTA cancelada(s) para aluno #%s',
            count, aluno.pk,
        )
    return count


# ---------------------------------------------------------------------------
# Troca de turma — reajusta cobranças PREVISTA ao novo valor
# ---------------------------------------------------------------------------

@transaction.atomic
def reajustar_ao_trocar_turma(aluno, turma_antiga, nova_turma, criado_por) -> int:
    """
    Ao trocar de turma: se a nova TabelaMensalidade for diferente, cancela as
    cobranças PREVISTA do mês atual em diante e regenera ao novo valor.
    Retorna a quantidade de cobranças regeneradas.
    """
    tabela_antiga = _tabela_mensalidade(turma_antiga.escola, turma_antiga.serie)
    tabela_nova   = _tabela_mensalidade(nova_turma.escola, nova_turma.serie)

    if tabela_nova is None:
        raise ValueError(
            f'A turma "{nova_turma}" não tem Tabela de Mensalidade configurada. '
            'Configure os valores antes de enturmar alunos nesta turma.'
        )

    # mesma tabela → nada a fazer
    if tabela_antiga and tabela_antiga.pk == tabela_nova.pk:
        return 0

    hoje      = date.today()
    mes_atual = date(hoje.year, hoje.month, 1)

    competencias = list(
        CobrancaAluno.objects
        .filter(
            aluno=aluno,
            tipo=TipoCobranca.MENSALIDADE,
            status=StatusCobranca.PREVISTA,
            competencia__gte=mes_atual,
        )
        .order_by('competencia')
        .values_list('competencia', flat=True)
    )

    if not competencias:
        return 0

    CobrancaAluno.objects.filter(
        aluno=aluno,
        tipo=TipoCobranca.MENSALIDADE,
        status=StatusCobranca.PREVISTA,
        competencia__in=competencias,
    ).update(status=StatusCobranca.CANCELADO)

    cfg      = _cfg_financeira(nova_turma.escola.pk)
    dia_venc = cfg.dia_vencimento if cfg else 10

    for comp in competencias:
        venc = comp.replace(day=min(dia_venc, _ultimo_dia_do_mes(comp)))
        _criar_cobranca(
            aluno=aluno,
            tipo=TipoCobranca.MENSALIDADE,
            competencia=comp,
            descricao=f'Mensalidade {comp.strftime("%b/%Y")}',
            valor=tabela_nova.valor_mensalidade,
            vencimento=venc,
            status=StatusCobranca.PREVISTA,
            criado_por=criado_por,
        )

    logger.info(
        'reajustar_ao_trocar_turma: %d cobrança(s) regenerada(s) para aluno #%s '
        '(R$ %.2f → R$ %.2f)',
        len(competencias), aluno.pk,
        float(tabela_antiga.valor_mensalidade) if tabela_antiga else 0,
        float(tabela_nova.valor_mensalidade),
    )
    return len(competencias)


# ---------------------------------------------------------------------------
# Cron: ativar cobranças PREVISTA → PENDENTE
# ---------------------------------------------------------------------------

def ativar_cobrancas():
    """Transiciona PREVISTA → PENDENTE para cobranças a N dias do vencimento."""
    hoje      = date.today()
    previstas = CobrancaAluno.objects.filter(status=StatusCobranca.PREVISTA).select_related('aluno__escola')

    cache_cfg: dict[int, int] = {}
    atualizadas = 0

    for c in previstas:
        escola_id = _escola_da_cobranca(c)
        if escola_id not in cache_cfg:
            cfg = _cfg_financeira(escola_id)
            cache_cfg[escola_id] = cfg.dias_antecedencia_ativacao if cfg else 5
        dias_ant = cache_cfg[escola_id]

        if c.vencimento - timedelta(days=dias_ant) <= hoje:
            c.status = StatusCobranca.PENDENTE
            c.save(update_fields=['status'])
            atualizadas += 1

    logger.info('ativar_cobrancas: %d cobrança(s) PREVISTA → PENDENTE', atualizadas)
    return atualizadas


# ---------------------------------------------------------------------------
# Cron: verificar vencimentos e calcular multa/juros
# ---------------------------------------------------------------------------

def verificar_vencimentos():
    """
    Para cobranças PENDENTE vencidas: aplica multa (uma vez) → VENCIDO.
    Para cobranças já VENCIDO: recalcula juros mensais.
    """
    hoje = date.today()

    cache_cfg: dict[int, tuple] = {}

    def _get_cfg(escola_id):
        if escola_id not in cache_cfg:
            cfg = _cfg_financeira(escola_id)
            if cfg:
                cache_cfg[escola_id] = (cfg.dias_tolerancia, cfg.multa_percentual, cfg.juros_percentual_mes)
            else:
                cache_cfg[escola_id] = (3, Decimal('2.0'), Decimal('1.0'))
        return cache_cfg[escola_id]

    # — PENDENTE → VENCIDO (aplica multa) —
    pendentes  = CobrancaAluno.objects.filter(status=StatusCobranca.PENDENTE).select_related('aluno__escola')
    atualizadas = 0
    for c in pendentes:
        tolerancia, multa_pct, _ = _get_cfg(_escola_da_cobranca(c))
        if c.vencimento + timedelta(days=tolerancia) < hoje:
            c.valor_multa = (c.valor_liquido * multa_pct / Decimal('100')).quantize(Decimal('0.01'))
            c.valor_final = c.valor_liquido + c.valor_multa + c.valor_juros
            c.status      = StatusCobranca.VENCIDO
            c.save(update_fields=['valor_multa', 'valor_final', 'status'])
            _notificar_vencimento(c)
            atualizadas += 1

    # — VENCIDO: recalcula juros mensais —
    vencidas = CobrancaAluno.objects.filter(status=StatusCobranca.VENCIDO).select_related('aluno__escola')
    for c in vencidas:
        _, _, juros_pct = _get_cfg(_escola_da_cobranca(c))
        meses = max(0, floor((hoje - c.vencimento).days / 30))
        c.valor_juros = (c.valor_liquido * juros_pct / Decimal('100') * meses).quantize(Decimal('0.01'))
        c.valor_final = c.valor_liquido + c.valor_multa + c.valor_juros
        c.save(update_fields=['valor_juros', 'valor_final'])

    logger.info('verificar_vencimentos: %d cobrança(s) marcadas VENCIDO', atualizadas)
    return atualizadas


# ---------------------------------------------------------------------------
# Webhook stub (Mercado Pago)
# ---------------------------------------------------------------------------

def processar_webhook(gateway: str, payload: dict):
    gateway_id = payload.get('id') or payload.get('gateway_id', '')
    if not gateway_id:
        logger.warning('processar_webhook: payload sem gateway_id — %s', payload)
        return

    try:
        cobranca = CobrancaAluno.objects.get(gateway=gateway, gateway_id=str(gateway_id))
    except CobrancaAluno.DoesNotExist:
        logger.warning('processar_webhook: cobrança não encontrada gateway_id=%s', gateway_id)
        return

    status_map = {
        'approved': StatusCobranca.PAGO,
        'pending':  StatusCobranca.PENDENTE,
        'rejected': StatusCobranca.CANCELADO,
    }
    novo_status = status_map.get(payload.get('status', ''))
    if novo_status and cobranca.status != novo_status:
        cobranca.status = novo_status
        cobranca.save(update_fields=['status'])
        logger.info('processar_webhook: cobrança #%s → %s', cobranca.pk, novo_status)
