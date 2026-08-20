from django import forms

from .models import GatewayCobranca, TipoCobranca

_INPUT = (
    'w-full px-3 py-2 text-sm bg-white dark:bg-slate-800 '
    'border border-slate-200 dark:border-slate-700 rounded-lg '
    'text-slate-900 dark:text-slate-100 focus:outline-none '
    'focus:ring-2 focus:ring-[#0d6efd]/30 focus:border-[#0d6efd] '
    'dark:[color-scheme:dark]'
)
_SELECT   = _INPUT
_TEXTAREA = _INPUT + ' resize-none'


class TabelaMensalidadeForm(forms.Form):
    """Formulário para criar/editar uma entrada na TabelaMensalidade."""
    from apps.financeiro.models import TabelaMensalidade

    serie             = forms.ModelChoiceField(
        label='Série', queryset=None,
        required=False, empty_label='— Padrão da escola —',
        widget=forms.Select(attrs={'class': _SELECT}),
        help_text='Deixe vazio para definir o valor padrão da escola.',
    )
    valor_matricula   = forms.DecimalField(
        label='Valor da Matrícula (R$)', max_digits=10, decimal_places=2,
        widget=forms.NumberInput(attrs={'class': _INPUT, 'step': '0.01', 'min': '0'}),
    )
    valor_mensalidade = forms.DecimalField(
        label='Valor da Mensalidade (R$)', max_digits=10, decimal_places=2,
        widget=forms.NumberInput(attrs={'class': _INPUT, 'step': '0.01', 'min': '0'}),
    )
    ativo             = forms.BooleanField(
        label='Ativo', required=False, initial=True,
        widget=forms.CheckboxInput(attrs={'class': 'w-4 h-4 rounded border-slate-300 text-[#0d6efd]'}),
    )

    def __init__(self, *args, escola=None, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.serie.models import Serie
        if escola:
            self.fields['serie'].queryset = Serie.objects.filter(escola=escola, ativo=True).order_by('segmento', 'ordem')
        else:
            self.fields['serie'].queryset = Serie.objects.none()


class CobrancaAvulsaForm(forms.Form):
    """Criação manual de cobrança avulsa (tipo AVULSO)."""
    descricao  = forms.CharField(
        label='Descrição', max_length=200,
        widget=forms.TextInput(attrs={'class': _INPUT, 'placeholder': 'Ex: Taxa de material didático'}),
    )
    valor      = forms.DecimalField(
        label='Valor (R$)', max_digits=10, decimal_places=2,
        widget=forms.NumberInput(attrs={'class': _INPUT, 'step': '0.01', 'min': '0'}),
    )
    vencimento = forms.DateField(
        label='Vencimento',
        widget=forms.DateInput(attrs={'class': _INPUT, 'type': 'date'}),
    )
    gateway    = forms.ChoiceField(
        label='Gateway', choices=GatewayCobranca.choices,
        widget=forms.Select(attrs={'class': _SELECT}),
    )


class ReajusteForm(forms.Form):
    """Reajuste de mensalidade por série a partir de uma competência."""
    serie                  = forms.ModelChoiceField(
        label='Série', queryset=None,
        required=False, empty_label='— Padrão da escola —',
        widget=forms.Select(attrs={'class': _SELECT}),
    )
    novo_valor_mensalidade = forms.DecimalField(
        label='Novo Valor da Mensalidade (R$)', max_digits=10, decimal_places=2,
        widget=forms.NumberInput(attrs={'class': _INPUT, 'step': '0.01', 'min': '0'}),
    )
    a_partir_de            = forms.DateField(
        label='A partir de (primeiro dia do mês)',
        widget=forms.DateInput(attrs={'class': _INPUT, 'type': 'date'}),
        help_text='Somente cobranças PREVISTAS a partir desta data serão atualizadas.',
    )

    def __init__(self, *args, escola=None, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.serie.models import Serie
        if escola:
            self.fields['serie'].queryset = Serie.objects.filter(escola=escola, ativo=True).order_by('segmento', 'ordem')
        else:
            self.fields['serie'].queryset = Serie.objects.none()


class RenegociacaoForm(forms.Form):
    """Renegociação de cobranças — exclusivo do Diretor."""
    valor_negociado = forms.DecimalField(
        label='Valor Total Negociado (R$)', max_digits=10, decimal_places=2,
        widget=forms.NumberInput(attrs={'class': _INPUT, 'step': '0.01', 'min': '0'}),
    )
    motivo          = forms.CharField(
        label='Motivo / Observação',
        widget=forms.Textarea(attrs={'class': _TEXTAREA, 'rows': 3}),
    )
