from django.db import models


class TipoCobranca(models.TextChoices):
    MATRICULA   = 'MATRICULA',   'Matrícula'
    MENSALIDADE = 'MENSALIDADE', 'Mensalidade'
    AVULSO      = 'AVULSO',      'Avulso'


class StatusCobranca(models.TextChoices):
    PREVISTA  = 'PREVISTA',  'Prevista'
    PENDENTE  = 'PENDENTE',  'Pendente'
    PAGO      = 'PAGO',      'Pago'
    VENCIDO   = 'VENCIDO',   'Vencido'
    CANCELADO = 'CANCELADO', 'Cancelado'


class GatewayCobranca(models.TextChoices):
    MERCADO_PAGO = 'MERCADO_PAGO', 'Mercado Pago'
    MANUAL       = 'MANUAL',       'Manual (físico)'


class FormaPagamento(models.TextChoices):
    DINHEIRO    = 'DINHEIRO',    'Dinheiro'
    PIX         = 'PIX',         'Pix'
    CARTAO      = 'CARTAO',      'Cartão'
    BOLETO      = 'BOLETO',      'Boleto'
    TRANSFERENCIA = 'TRANSFERENCIA', 'Transferência'
    GATEWAY     = 'GATEWAY',     'Gateway (automático)'


class StatusAssinaturaRecorrente(models.TextChoices):
    ATIVA    = 'ATIVA',    'Ativa'
    PAUSADA  = 'PAUSADA',  'Pausada'
    CANCELADA = 'CANCELADA', 'Cancelada'


# ---------------------------------------------------------------------------
# TabelaMensalidade — substitui PlanoFinanceiro
# ---------------------------------------------------------------------------

class TabelaMensalidade(models.Model):
    escola            = models.ForeignKey(
        'escola.UnidadeEscolar',
        on_delete=models.CASCADE,
        related_name='tabelas_mensalidade',
        verbose_name='Escola',
    )
    serie             = models.ForeignKey(
        'serie.Serie',
        on_delete=models.CASCADE,
        null=True, blank=True,
        related_name='tabelas_mensalidade',
        verbose_name='Série',
        help_text='Deixe vazio para definir o valor padrão da escola.',
    )
    valor_matricula   = models.DecimalField(
        'Valor da Matrícula (R$)', max_digits=10, decimal_places=2,
    )
    valor_mensalidade = models.DecimalField(
        'Valor da Mensalidade (R$)', max_digits=10, decimal_places=2,
    )
    ativo             = models.BooleanField('Ativo', default=True)

    class Meta:
        verbose_name        = 'Tabela de Mensalidade'
        verbose_name_plural = 'Tabelas de Mensalidade'
        unique_together     = (('escola', 'serie'),)
        ordering            = ['escola', 'serie__ordem']

    def __str__(self):
        if self.serie:
            return f'{self.serie} — R$ {self.valor_mensalidade}/mês'
        return f'Padrão ({self.escola}) — R$ {self.valor_mensalidade}/mês'


# ---------------------------------------------------------------------------
# CobrancaAluno — reestruturada
# ---------------------------------------------------------------------------

class CobrancaAluno(models.Model):
    aluno                  = models.ForeignKey(
        'aluno.Aluno',
        on_delete=models.CASCADE,
        related_name='cobrancas',
        verbose_name='Aluno',
    )
    tipo                   = models.CharField(
        'Tipo', max_length=15,
        choices=TipoCobranca.choices,
        default=TipoCobranca.MENSALIDADE,
    )
    competencia            = models.DateField(
        'Competência', null=True, blank=True,
        help_text='Primeiro dia do mês de referência (ex: 2026-03-01 = mar/2026). Vazio para matrícula.',
    )
    descricao              = models.CharField('Descrição', max_length=200)
    valor_bruto            = models.DecimalField(
        'Valor Bruto (R$)', max_digits=10, decimal_places=2,
    )
    valor_liquido          = models.DecimalField(
        'Valor Líquido (R$)', max_digits=10, decimal_places=2,
        help_text='Valor bruto menos desconto (desconto = 0 por ora).',
    )
    valor_multa            = models.DecimalField(
        'Multa (R$)', max_digits=10, decimal_places=2, default=0,
    )
    valor_juros            = models.DecimalField(
        'Juros (R$)', max_digits=10, decimal_places=2, default=0,
    )
    valor_final            = models.DecimalField(
        'Valor Final (R$)', max_digits=10, decimal_places=2,
        help_text='Valor líquido + multa + juros.',
    )
    vencimento             = models.DateField('Vencimento')
    status                 = models.CharField(
        'Status', max_length=15,
        choices=StatusCobranca.choices,
        default=StatusCobranca.PREVISTA,
    )
    gateway                = models.CharField(
        'Gateway', max_length=20,
        choices=GatewayCobranca.choices,
        default=GatewayCobranca.MANUAL,
    )
    gateway_id             = models.CharField(
        'ID no Gateway', max_length=120, blank=True,
        help_text='ID da transação no gateway (vazio para pagamentos manuais).',
    )
    recorrente             = models.BooleanField(
        'Recorrente', default=False,
        help_text='Cobrança gerenciada por subscription no gateway.',
    )
    assinatura_id          = models.CharField(
        'ID da Assinatura', max_length=120, blank=True,
        help_text='ID da subscription no Mercado Pago.',
    )
    reemissao_de           = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='reemissoes',
        verbose_name='Reemissão de',
    )
    criado_em              = models.DateTimeField('Criado em', auto_now_add=True)
    criado_por             = models.ForeignKey(
        'core.Usuario',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='cobrancas_criadas',
        verbose_name='Criado por',
    )

    class Meta:
        verbose_name        = 'Cobrança'
        verbose_name_plural = 'Cobranças'
        ordering            = ['-vencimento', '-criado_em']

    def __str__(self):
        return f'{self.aluno.nome_completo} — {self.descricao} ({self.get_status_display()})'

    @property
    def responsavel_financeiro(self):
        """Responsável ativo atual do aluno — consultado dinamicamente, nunca armazenado."""
        vinculo = (
            self.aluno.responsaveis
            .filter(ativo=True)
            .select_related('responsavel')
            .first()
        )
        return vinculo.responsavel if vinculo else None

    def save(self, *args, **kwargs):
        self.valor_final = self.valor_liquido + self.valor_multa + self.valor_juros
        super().save(*args, **kwargs)

    @property
    def desconto(self):
        return max(self.valor_bruto - self.valor_liquido, 0)

    @property
    def esta_atrasada(self):
        from django.utils import timezone
        return self.status == StatusCobranca.PENDENTE and self.vencimento < timezone.now().date()

    @property
    def total_pago(self):
        return self.pagamentos.aggregate(
            total=models.Sum('valor_pago')
        )['total'] or 0

    @property
    def quitada(self):
        return self.total_pago >= self.valor_final


# ---------------------------------------------------------------------------
# RegistroPagamento — suporte a pagamento parcial
# ---------------------------------------------------------------------------

class RegistroPagamento(models.Model):
    cobranca        = models.ForeignKey(
        CobrancaAluno,
        on_delete=models.CASCADE,
        related_name='pagamentos',
        verbose_name='Cobrança',
    )
    valor_pago      = models.DecimalField('Valor Pago (R$)', max_digits=10, decimal_places=2)
    pago_em         = models.DateTimeField('Pago em')
    forma_pagamento = models.CharField(
        'Forma de Pagamento', max_length=15,
        choices=FormaPagamento.choices,
        default=FormaPagamento.DINHEIRO,
    )
    registrado_por  = models.ForeignKey(
        'core.Usuario',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='pagamentos_registrados',
        verbose_name='Registrado por',
    )
    observacao      = models.TextField('Observação', blank=True, default='')
    criado_em       = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'Registro de Pagamento'
        verbose_name_plural = 'Registros de Pagamento'
        ordering            = ['-pago_em']

    def __str__(self):
        return f'R$ {self.valor_pago} — {self.cobranca}'


# ---------------------------------------------------------------------------
# Renegociacao — exclusivo do Diretor
# ---------------------------------------------------------------------------

class Renegociacao(models.Model):
    escola              = models.ForeignKey(
        'escola.UnidadeEscolar',
        on_delete=models.CASCADE,
        related_name='renegociacoes',
        verbose_name='Escola',
    )
    responsavel         = models.ForeignKey(
        'responsavel.PerfilResponsavel',
        on_delete=models.CASCADE,
        related_name='renegociacoes',
        verbose_name='Responsável',
    )
    cobranças_originais = models.ManyToManyField(
        CobrancaAluno,
        related_name='renegociacoes_origem',
        verbose_name='Cobranças Originais',
    )
    valor_original      = models.DecimalField(
        'Valor Original (R$)', max_digits=10, decimal_places=2,
    )
    valor_negociado     = models.DecimalField(
        'Valor Negociado (R$)', max_digits=10, decimal_places=2,
    )
    desconto_concedido  = models.DecimalField(
        'Desconto Concedido (R$)', max_digits=10, decimal_places=2, default=0,
    )
    motivo              = models.TextField('Motivo')
    aprovado_por        = models.ForeignKey(
        'core.Usuario',
        on_delete=models.SET_NULL,
        null=True,
        related_name='renegociacoes_aprovadas',
        verbose_name='Aprovado por',
    )
    criado_em           = models.DateTimeField('Criado em', auto_now_add=True)
    cobranças_geradas   = models.ManyToManyField(
        CobrancaAluno,
        related_name='renegociacoes_destino',
        verbose_name='Cobranças Geradas',
        blank=True,
    )

    class Meta:
        verbose_name        = 'Renegociação'
        verbose_name_plural = 'Renegociações'
        ordering            = ['-criado_em']

    def __str__(self):
        return f'Renegociação {self.pk} — {self.responsavel} (R$ {self.valor_negociado})'


# ---------------------------------------------------------------------------
# AssinaturaRecorrente — subscription de cartão (fluxo completo em P04)
# ---------------------------------------------------------------------------

class AssinaturaRecorrente(models.Model):
    responsavel             = models.ForeignKey(
        'responsavel.PerfilResponsavel',
        on_delete=models.CASCADE,
        related_name='assinaturas_recorrentes',
        verbose_name='Responsável',
    )
    aluno                   = models.ForeignKey(
        'aluno.Aluno',
        on_delete=models.CASCADE,
        related_name='assinaturas_recorrentes',
        verbose_name='Aluno',
    )
    gateway_subscription_id = models.CharField(
        'ID da Subscription no Gateway', max_length=200, unique=True,
    )
    valor                   = models.DecimalField('Valor (R$)', max_digits=10, decimal_places=2)
    dia_cobranca            = models.PositiveSmallIntegerField(
        'Dia de Cobrança',
        help_text='Dia do mês em que o gateway debita (1–28).',
    )
    status                  = models.CharField(
        'Status', max_length=10,
        choices=StatusAssinaturaRecorrente.choices,
        default=StatusAssinaturaRecorrente.ATIVA,
    )
    inicio                  = models.DateField('Início')
    fim                     = models.DateField('Fim', null=True, blank=True)
    criado_em               = models.DateTimeField('Criado em', auto_now_add=True)

    class Meta:
        verbose_name        = 'Assinatura Recorrente'
        verbose_name_plural = 'Assinaturas Recorrentes'
        ordering            = ['-criado_em']

    def __str__(self):
        return f'{self.aluno} — {self.get_status_display()} (R$ {self.valor}/mês)'
