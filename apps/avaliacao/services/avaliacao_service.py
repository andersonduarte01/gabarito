from decimal import Decimal

from django.db import transaction

from apps.avaliacao.models import (
    Avaliacao, NotaAluno, OpcaoResposta, Questao, RespostaAluno, TipoQuestao,
)


def criar(escola, dados: dict) -> Avaliacao:
    return Avaliacao.objects.create(escola=escola, **dados)


def editar(avaliacao: Avaliacao, dados: dict) -> Avaliacao:
    for campo, valor in dados.items():
        setattr(avaliacao, campo, valor)
    avaliacao.save()
    return avaliacao


def publicar(avaliacao: Avaliacao) -> None:
    from apps.avaliacao.models import StatusAvaliacao
    avaliacao.status = StatusAvaliacao.PUBLICADA
    avaliacao.save(update_fields=['status'])


def despublicar(avaliacao: Avaliacao) -> None:
    from apps.avaliacao.models import StatusAvaliacao
    avaliacao.status = StatusAvaliacao.RASCUNHO
    avaliacao.save(update_fields=['status'])


def encerrar(avaliacao: Avaliacao) -> None:
    from apps.avaliacao.models import StatusAvaliacao
    avaliacao.status = StatusAvaliacao.ENCERRADA
    avaliacao.save(update_fields=['status'])


@transaction.atomic
def adicionar_questao(avaliacao: Avaliacao, dados: dict) -> Questao:
    # ClearableFileInput retorna False quando o campo está vazio sem upload
    dados = {k: (None if v is False else v) for k, v in dados.items()}
    return Questao.objects.create(avaliacao=avaliacao, **dados)


def remover_questao(questao: Questao) -> None:
    questao.delete()


@transaction.atomic
def adicionar_opcao(questao: Questao, dados: dict) -> OpcaoResposta:
    # Apenas tipos de resposta única impõem "uma correta por vez"
    _tipos_unica = (
        TipoQuestao.MULTIPLA_ESCOLHA,
        TipoQuestao.VERDADEIRO_FALSO,
    )
    if dados.get('correta') and questao.tipo in _tipos_unica:
        questao.opcoes.filter(correta=True).update(correta=False)
    return OpcaoResposta.objects.create(questao=questao, **dados)


def remover_opcao(opcao: OpcaoResposta) -> None:
    opcao.delete()


@transaction.atomic
def lancar_nota_manual(avaliacao: Avaliacao, aluno, nota, ausente: bool = False, observacao: str = '') -> NotaAluno:
    # Garante que a nota não exceda o máximo definido
    if nota is not None:
        nota = max(Decimal('0'), min(nota, avaliacao.nota_maxima))

    nota_obj, _ = NotaAluno.objects.update_or_create(
        avaliacao=avaliacao, aluno=aluno,
        defaults={'nota': nota, 'ausente': ausente, 'observacao': observacao},
    )
    if avaliacao.periodo_letivo_id:
        from apps.boletim.services import boletim_service
        boletim_service.calcular_periodo(aluno, avaliacao.materia, avaliacao.periodo_letivo)
    return nota_obj


@transaction.atomic
def submeter_respostas(avaliacao: Avaliacao, aluno, respostas: dict) -> list:
    """
    respostas: {str(questao_pk): {'opcao': pk|None, 'opcoes': [pk], 'texto': str}}
    Auto-corrige tipos objetivos; DISCURSIVA fica pendente de correção manual.
    """
    _OBJETIVOS_UNICO = (TipoQuestao.MULTIPLA_ESCOLHA, TipoQuestao.VERDADEIRO_FALSO)

    registros = []
    for questao in avaliacao.questoes.prefetch_related('opcoes').all():
        dados = respostas.get(str(questao.pk), {})
        registro, _ = RespostaAluno.objects.get_or_create(questao=questao, aluno=aluno)

        if questao.tipo in _OBJETIVOS_UNICO:
            opcao_id = dados.get('opcao')
            try:
                opcao = questao.opcoes.get(pk=int(opcao_id)) if opcao_id else None
            except (OpcaoResposta.DoesNotExist, ValueError, TypeError):
                opcao = None
            registro.opcao_escolhida = opcao
            registro.nota_questao    = questao.pontuacao if (opcao and opcao.correta) else Decimal('0')
            registro.corrigida       = True

        elif questao.tipo == TipoQuestao.MULTIPLAS_RESPOSTAS:
            opcao_ids = [int(x) for x in dados.get('opcoes', []) if x]
            registro.resposta_json = {'opcoes': opcao_ids}
            corretas = set(questao.opcoes.filter(correta=True).values_list('pk', flat=True))
            registro.nota_questao  = questao.pontuacao if set(opcao_ids) == corretas else Decimal('0')
            registro.corrigida     = True

        elif questao.tipo == TipoQuestao.RESPOSTA_CURTA:
            texto = dados.get('texto', '').strip()
            registro.resposta_texto = texto
            if questao.gabarito_json:
                gabarito = questao.gabarito_json.get('texto', '')
                cs       = questao.gabarito_json.get('case_sensitive', False)
                acertou  = (texto == gabarito) if cs else (texto.lower() == gabarito.lower())
                registro.nota_questao = questao.pontuacao if acertou else Decimal('0')
                registro.corrigida    = True
            else:
                registro.corrigida = False

        elif questao.tipo == TipoQuestao.DISCURSIVA:
            registro.resposta_texto = dados.get('texto', '')
            registro.corrigida      = False
            registro.nota_questao   = None

        registro.save()
        registros.append(registro)

    _tentar_calcular_nota(avaliacao, aluno)
    return registros


def _tentar_calcular_nota(avaliacao: Avaliacao, aluno):
    """Cria/atualiza NotaAluno se todas as questões já foram corrigidas."""
    questao_ids = list(avaliacao.questoes.values_list('pk', flat=True))
    if not questao_ids:
        return None
    respostas = list(
        RespostaAluno.objects.filter(questao_id__in=questao_ids, aluno=aluno)
    )
    if len(respostas) < len(questao_ids):
        return None
    if not all(r.corrigida for r in respostas):
        return None
    total = sum(r.nota_questao or Decimal('0') for r in respostas)
    total = min(total, avaliacao.nota_maxima)
    return lancar_nota_manual(avaliacao, aluno, total)


def ja_respondeu(avaliacao: Avaliacao, aluno) -> bool:
    """True se o aluno já enviou resposta para todas as questões."""
    total = avaliacao.questoes.count()
    if total == 0:
        return False
    return RespostaAluno.objects.filter(questao__avaliacao=avaliacao, aluno=aluno).count() >= total


@transaction.atomic
def lancar_notas_em_massa(avaliacao: Avaliacao, entradas: list) -> int:
    """
    entradas: [{'aluno_id': pk, 'nota': Decimal|None, 'ausente': bool, 'observacao': str}]
    Retorna contagem de notas salvas.
    """
    from apps.aluno.models import Aluno
    count = 0
    alunos = {a.pk: a for a in Aluno.objects.filter(pk__in=[e['aluno_id'] for e in entradas])}
    for entrada in entradas:
        aluno = alunos.get(entrada['aluno_id'])
        if aluno is None:
            continue
        lancar_nota_manual(
            avaliacao=avaliacao,
            aluno=aluno,
            nota=entrada.get('nota'),
            ausente=bool(entrada.get('ausente')),
            observacao=entrada.get('observacao', ''),
        )
        count += 1
    return count
