# Vocabulário da linguagem de processamento

Apêndice do [guia de estilo](vertical-pipelines.md). O blueprint continua sendo o código, não esta tabela. Aqui o dono pode revisar os nomes repetidos sem procurar cada arquivo. Nomes propostos abaixo ainda não são decisões dele; sua utilização no esqueleto não obriga mantê-los após o walkthrough.

## Definidos pelo dono

| Nome | Significado único | Onde procurar |
| --- | --- | --- |
| `run.py` e `run` | Entrada pública e composição completa do processamento local | Arquivo e definição de função, inclusive `async def run` |
| `Pipe` | Objeto fluente do processamento | Classe local; o pacote fornece o domínio |
| `get(initial)` | Factory com a preparação inicial declarada | Começo da cadeia; não é getter de propriedade |
| `Container` | Dataclass local com campos fixos, vazios inicialmente | Contrato dos intermediários |
| `self.container` | Estado intermediário transformado pelas etapas | Leituras/escritas dos métodos |
| `materialize` | Terminal que entrega a saída do processo | Fim da composição local; efeitos precisam de contrato |

Não manter aliases have/result/self.context que dividam a linguagem. O nome de um tipo de domínio, como CallResult, não é um alias do método terminal.

## Propostas do coordenador para revisão

| Nome | Papel proposto | Limite da proposta |
| --- | --- | --- |
| `Input` / `Output` | Contratos da fronteira de um processamento, qualificados pelo pacote | Não renomear mecanicamente todo tipo de domínio nem criar wrappers vazios |
| `contracts.py` | Entrada/saída e portas públicas do pacote | Separar quando melhora a leitura, sem quota de arquivos |
| `container.py` | Dataclass Container local | Não é arquivo de configurações nem megacontexto global |
| `pipeline.py` | Classe Pipe e transformações locais | O run continua mostrando a história; não esconder sequência aqui |
| `validate_*` | Verificar um contrato e falhar explicitamente | Não implica corrigir, completar ou inventar valores |
| `prepare_*` | Preparar um recurso/valor que será usado depois | Não prova ausência de I/O; declarar efeitos |
| `project_*` | Construir visão delimitada de dados existentes | Não amplia audiência nem transforma opinião em fato |
| `admit_*` | Admitir proposta conforme autoridade/contrato daquele domínio | Diferente de parsing e diferente de commit |
| `commit` | Publicar uma mudança canônica com recibo/resultado explícito | Não usar como sinônimo de atualizar um campo local |
| `*Receipt` | Evidência do resultado/estado de um efeito | Não significa necessariamente sucesso ou durabilidade completa |

Os verbos são candidatos para significados realmente recorrentes, **não fases obrigatórias de todas as pipelines**. Métodos preservam seus nomes de domínio. Só consolidar um padrão depois de identificar usos concretos; evitar inventar vocabulário para problemas que ainda não apareceram.

## Primeiro uso concreto, ainda parcial

`backend_logic/catalog/scenarios/list/` já usa Input/Output, Container e Pipe com a composição em run.py. Seus métodos ainda são stubs identificáveis. `resolve_directory`, `read_entries`, `select_names` e `sort_names` são nomes locais legíveis; não viraram um framework universal de catalogação.

`tests/test_scenario_list_skeleton.py` demonstra o contrato do pacote e um trecho iniciado depois da leitura, com fake separado e Container tipado. Isso verifica estrutura/argumentos/ordem, não implementa a listagem nem demonstra equivalência do produto.

A tabela será revista durante a construção do restante da árvore. Não declarar padrões consolidados apenas porque um primeiro exemplo existe.

## Precisão dos nomes e tipos no ensaio atual

O guia111r5 exige tipagem estrita e simulação das interações antes do enxame. Nomes não substituem tipos: um registro conhecido não vira dict genérico só porque recebeu um nome bonito. Dados brutos podem entrar por JSON tipado na fronteira; os filhos devem produzir os contratos específicos prometidos.

Padrões adicionais em observação, para revisão do dono:

- `*Definition`: configuração autoral ainda não resolvida/materializada em sessão. Exemplo real: ScenarioDefinition; não é projeção para um modelo.
- `*Dimensions`: conjunto declarado de dimensões de uma espécie de entidade, não um mapa livre de quaisquer propriedades. Exemplo real: ActorDimensions exige vitality.
- `*State`: vocabulário fechado quando o domínio realmente o define. Exemplo real: ApertureState não é VitalityState; PhysicalValue carrega esse parâmetro de tipo.
- `*Entity`: entidade canônica tipada por sua espécie. ActorEntity/PassageEntity/etc formam uma união discriminada PhysicalEntity. ContainerEntity é um objeto físico, não o Container da pipeline.

PhysicalTransition continua candidato não admitido; seus valores brutos não recebem artificialmente um tipo que prometa admissão. A passagem ao estado canônico requer outra autoridade/validação. Não transformar todos esses sufixos em obrigação estética para classes sem esse significado.

Em presets, PresetName é um nome nominal produzido depois da normalização/validação; construir esse NewType sozinho não valida nada. RecordRead representa leitura concluída e pode conter ausência; None no campo do Container significa que a leitura ainda não ocorreu. StoredAvatar contém bytes; AvatarReference contém apenas metadados de entrega. Esses nomes são propostas, não um framework universal de wrappers. PresetView é visão do dono para autoria, não contexto de modelo.

Na listagem de presets, Candidate guarda origem e stem ainda não admitido. Nome normalizado não prova identidade com o arquivo descoberto: essa relação tem etapa própria. Em save, AvatarSelection representa preparação concluída e pode conter ausência legítima; não equivale a uma etapa não executada. Clock é uma porta local de tempo explícita, não singleton ou framework obrigatório. São nomes propostos para esses significados concretos.

O leitor de cenários e o decoder já são ensaiados através de seus runs reais, com fakes tipados, entradas diferentes, preservação de campos e falhas de composição/lock. Verificações estáticas negativas rejeitam troca de inputs/estágios/dimensões. Isso demonstra algumas fronteiras do esqueleto, não correção de toda a arquitetura nem uma taxa de acerto medida para agentes.

No bootstrap da Experience, stage indica a tentativa atual; completed_stage só avança depois de uma chamada retornar. Isso não promete rollback ou durabilidade de todos os efeitos do plugin. AlreadyRecorded significa que o sentinela de conclusão existe, não que a instalação foi reinspecionada. Deferred distingue falha adiada de sucesso. Installer e Reporter são portas locais com operações explícitas, ainda não implementações nem framework de passos genéricos. Todos esses nomes são propostas.

ApplicationSettings é somente a parcela de políticas da aplicação, não sinônimo de configuração completa, provider admitido ou credencial pronta. RecentTurnCount, ThresholdPercent, Probability e AutonomousBeatLimit separam unidades nominais; seus construtores não validam intervalos. CompactionPolicy, AutoEventPolicy e StoryDirection agrupam campos conhecidos sem guardar um registro de domínio em JSON genérico. São propostas locais, não sufixos obrigatórios para todos os pacotes.

Configuration significa o conjunto admitido de políticas e providers, não publicação ou autenticação. ProviderId/SecretName são identidades nominais, não enum de vendors fixos. Registry é um snapshot explícito do dono do boot; ProviderSpec declara admissão/defaults/políticas sem acessar runtime global. ProviderSettings explicita campos comuns; cada adapter possui sua extensão concreta tipada atrás de ProviderExtension. Sua saída JSON é codec externo, não armazenamento genérico de estado do domínio. Esses nomes/portas continuam propostas para o walkthrough.

PublicProviderDocument é documento de saída do codec por provider, não um ProviderRecord nem prova isolada de ausência global de segredos. A composição pública completa considera também aplicação e demais providers antes de materialize. O Output raiz explicita campos conhecidos do wire; extensões dinâmicas permanecem JSON apenas nessa fronteira externa. “Público” aqui significa resposta para o owner, nunca contexto para modelos ou personagens; os guardas continuam stubs/propostas.

PrivateConfigDocument e PrivateProviderDocument são documentos sensíveis da fronteira de persistência, não respostas HTTP nem estado canônico alternativo. ConfigResultError preserva conhecimento da publicação quando a montagem do resultado falha; não significa rollback. O save recebe o lock reentrante do dono, sem criar singleton. application/encode é compartilhado por uso real, não um dispatcher genérico de serialização/projeção.

Na carga, Missing é ausência observada, Found é leitura concluída mesmo quando o JSON vale null, e None no Container é etapa não executada. Existing não implica nova publicação; Created carrega confirmação e recibo da criação. DefaultCandidate é documento candidato da fronteira de defaults dos adapters, não Configuration admitida. Os nomes explicitam estados diferentes; não são wrappers obrigatórios para todo processo.

UpdateCandidate é submissão sensível normalizada antes da admissão, não PATCH genérico nem Configuration. Effects em UpdateError registra publicações conhecidas de criação/substituição, sem apagar uma com a outra. Stage é tentativa; CompletedStage é chamada retornada. Recibo ausente no erro significa desconhecimento desse recibo, não rollback; a saída de sucesso exige recibo final. Esses nomes são propostas locais para ler este fluxo, não um executor universal de etapas.

ActiveConfiguration é seleção privada tipada de aplicação/provider, não contexto de modelo nem configuração pública. RequestDefaults marca uma cópia inicial por chamada, não alvo efetivo autorizado. snapshot é uma operação de isolamento de dados cuja semântica precisa ser ensaiada; nome/tipo/Self não congelam objetos nem garantem cópia. A extensão concreta possui sua própria operação de snapshot, sem forçar JSON ou deepcopy genérico no core.

EffectiveTarget explicita provider/modelo/endpoint/thinking desta tentativa; TargetConfiguration não prova consistência com payload ainda não preparado nem autorização de grant. ModelName e ApiBase distinguem argumentos, sem validar seus valores. configured_extension é política armazenada, não override efetivo de thinking. Credentials é material privado de despacho; CredentialRejectedError conserva material rejeitado, e o dono da chamada, não resolve_once, decide recuperação limitada.

Definition, no pacote de schema, é uma árvore de campos conhecidos; AdmittedSchema marca conclusão da admissão, não imutabilidade nem uma resposta validada. SchemaDocument é serialização externa. ConstConstraint(None) é uma restrição explícita a null, diferente de campo ausente; ItemCount e TextLength evitam confusão de unidades. DefinitionIdentity é identidade transitória para a linhagem de recursão, não ID de domínio, chave persistida ou cache global.

Annotation contém somente literal externo de title/description, inclusive JSON não textual; não é uma Definition escondida em dict. Annotation(None) mantém null explícito. Keyword é o conjunto fechado das16keywords; Definition.keyword_order registra presença e ordem de cada nó, sem duplicar valores do schema. Um campo de constraint None com sua keyword presente preserva o null wire; ausente da ordem e sem valor não é emitido. Árvores construídas diretamente sem ordem wire usam a ordem explícita do encoder.

DecodedJson declara que a sintaxe já foi tratada; CheckedValue marca checagem contra um schema específico. Nenhum deles substitui o registro de domínio de um papel. ObjectOutput e ValueOutput distinguem a raiz solicitada; checked_schema=None significa ramo sem schema, não validação universal. Property/Index formam caminho diagnóstico privado. ValueResultError/AdmissionResultError são falhas terminais internas, distintas de ValueValidationError e sem autorização para retry.

ForbiddenProperty é uma alternativa privada da seleção de filhos, não um valor admitido. Mantém a rejeição em sua posição para que validações recursivas anteriores ocorram primeiro; selecionar não significa que todos os filhos passaram. Nenhum efeito externo é enfileirado nessa seleção.

Fresh/Recorded distinguem preparação nova de corpo já adaptado. ResponseContract é a semântica solicitada; envelope é a codificação HTTP JSON/SSE, não outro nome para essa semântica. PreparedRequest é candidato; BoundRequest indica checagem de preparação, nunca grant, autorização ou envio. RequestBody é payload externo. AbsoluteEndpoint/ClientRelativeEndpoint mantêm explícita a dependência de um client/base apropriado sem escolher host silenciosamente.

SchemaResponse distingue JsonSchema nomeado de JsonSchemaEnvelope com campos externos ordenados e SchemaDefinitionSlot sem segundo valor. Name/strict/extensões preservam presença e JSON nativo; definition é a única autoridade de validação local. SchemaEnvelopeDocument é serialização completa para adapters, distinta de SchemaDocument interno e de PreparedRequest.envelope HTTP. SchemaEnvelopeEvidence é metadata wire sanitizada, não schema readmitido. Model.call_json é uma fachada de operação; Binding/ModelAccess/AccessObserver são privados do core, sem GameState/config/client na interface retornada. Observação de acesso não concede permissão nem confirma dispatch; contexto tipado não prova sessão, lock, agência ou projeção.

CapturedResponse contém bytes já decodificados de Content-Encoding e headers normalizados, não status aceito nem prova de limite. DecodedBytes não são um envelope JSON/SSE, e JsonEnvelope não é o JSON contido na resposta do modelo. JsonPayload(null) difere de DoneSignal; marcador de fim não confirma resultado de qualquer provider. CaptureResultError/EnvelopeResultError guardam trabalho concluído e não autorizam replay de geração.

ProviderContent é texto selecionado pelo extrator do provider, ainda sem normalização, parsing JSON ou admissão de papel. ExtractedResponse permite conteúdo vazio; ausência de candidato é outra condição. UsageDocument é evidência externa privada, não um saco de registros de domínio. Cache hit/miss opcionais têm unidades TokenCount, não prova de limites ou relação entre si. ExtractionResultError preserva candidato pós-callback sem retry; ExtractionError separa JSON/KeyError de envelope inválido/falha interna, para classificação explícita pelo futuro owner da chamada.

SessionState é estado canônico privado, não ScenarioDefinition de autoria nem estado projetado para leitor. Character/Mind/Body canônicos exigem todos os campos; não incorporam defaults do catálogo. ActorId e SessionId distinguem identidades de roteamento, sem validá-las nem torná-las nomes públicos. ControlOwnership e sentinelas Player/Narrator pertencem somente ao programa; repr restrito não prova privacidade de prompts ou serializações.

UndoSnapshot agrupa os campos pré-input, agora incluindo WatcherState como correção explícita. InputRecord.before é essa única âncora tipada, não um dict nem cópias por texto. InputHistory(compacted_through, inputs) preserva o prefixo resumido e o sufixo desfazível; cada input contém zero ou mais HistoryRecords textuais. Clock é derivado do último input ou do piso, não revision/narrative_tick. Direction contém segredo de planejamento; Perspective contém memória subjetiva; Dispositions contém escalares code-owned. FrontEvent/PhysicalReceipt são ocorrência/evidência, diferentes de propostas, mas exigem admissão. Tipos não conferem autoridade de commit.

PluginDocuments.by_plugin mantém documentos externos opacos de namespaces dinâmicos na fronteira de persistência/SDK; somente o plugin dono conhece seu schema. Não é destino para campos conhecidos do core nem autorização de acesso: cada dono decodifica seu documento para registros próprios. DocumentRead diferencia etapa não executada de leitura terminada com null/ausência; sessions.state.load.Output conserva a mesma distinção para o snapshot privado. Load exige lock já possuído; state.read adquire o lock e chama load. Nenhum desses tipos é DTO HTTP, cache canônico, codec pronto ou decisão de versão persistida.

ReaderState é a allowlist projetada, diferente de SessionState e de ReaderStateDocument (wire do frontend). ReaderActor conserva routing_id estrutural separado de label. ReaderHistory não contém snapshots; ObservedTag não é consulta à física canônica atual; ReaderDecision usa source_refs públicos. project.Scope retém somente conhecimento de identidade necessário à projeção, e EventProjection.visible_sources delimita as referências utilizáveis por decisões. A projeção Reader não substitui contextos de modelo nem admissão de um papel.

OutputTexts contém apenas os textos selecionados para a operação. OutputContext é contexto privado confiável do hook, não payload de modelo nem sandbox. OutputFilter é um port de cadeia estrita por registro; não implementa sozinho registry/DAG/SDK/crash policy. Na leitura state, somente history/{index}/content é transformável; conversation.BoundaryError mantém operation_id=None e committed=False, sem retenção nem replay automático. Outros tipos de operação não herdam automaticamente essa política de leitura.

Checkpoint é o conteúdo imutável completo; CompactionEntry é sua referência no estado. PluginDelta tipa caminho/existência e confina JSON aos valores externos do plugin. EncodedState/EncodedCheckpoint e HistoryImage são bytes na fronteira wire, não registros opacos de domínio. PublicationReport separa NotAttempted, UncertainWrite ou KnownWrite para checkpoint/estado; erro não implica NOT_PUBLISHED. Publisher não é dono do turno, admissão ou lock. Schema35/5 está escolhido em session-schema.md, sem migração; hashes cobrem a história wire com piso, âncoras e autores históricos. UndoDraft é candidato restaurado, ainda sem incremento de revisão/publicação; RestoredHistory e Partition também não executam as operações inteiras. NoUndo significa ausência de âncora retida, não clock zero. AudienceOrigin inclui whisper, zone e cluster conforme os produtores.

Submission é texto+metadados candidatos; CheckedSubmission marca somente a verificação de vazio/skip, não admissão de sessão nem autoridade. InputTexts são os quatro textos transformáveis; Routing separa force pedido, skip e audiência validada por presença, que ainda não é audiência física. ResolvedInput traz force efetivo, resposta explicitamente ligada e changed fields somente speech/thought/action, sem event. SubmittedObservation e EffectiveObservation são efeitos de audit distintos, não GameState ou payload público; não adicionam audience/responding_to ao log fonte. InputContext privado não é modelo/sandbox. InputFilter retorna só textos; adaptar SDK/plugins, não restaurar campos mutáveis de controle no retorno. conversation.BoundaryError une os metadados fechados das falhas input/output, mantendo políticas e committed explícitos por caller.

PreparedInput conserva baseline privado pós-filtro, número/revisão fixados, âncora e textos pendentes. InputDraft é cópia para probe/resolução, não input aceito. CompactedState delimita somente efeitos history/summary/plugins/entry/checkpoint; não é status/progress/recibo de compactação. NeedsFinalization/NoInputAccepted decidem o ramo após o loop, antes de planning/hooks/admissão final/revisão/publicação. Grupo pendente vazio sozinho não prova aceitação. Os novos nomes são contratos locais, não framework de processos.

Autoria histórica é distinta da numeração do input: desde schema34/checkpoint4 speaker é ActorId/Narrator, nunca Player resolvido pelo controlador atual. O produtor captura ator registrado não reservado; InputHistory.validate rejeita Player mesmo envolvido nominalmente em ActorId. Preparação/undo/restore/hash reais preservam autoria em fixtures com controle alterado. Current35/5 rejeita34/4 e anteriores, sem migração, e registra as correções de visibilidade lexical. Reader.scope captura identidades sem memória e roster dirigido; reader.history seleciona por autoria/audiência ANTES de chamar identity.text. Somente prose/label são modos admitidos: prosa exige PersonViews completos dos outros atores; label recebe texto já autorizado/rotulado. A transformação lexical não é prova de conhecimento ou admissão de conteúdo; o modo especulativo belief foi removido, não preservado como compatibilidade. Labels preservam alias acreditado; o helper não recebe estado/minds/body/controle. Eventos/receipts, operações públicas e contextos próprios dos modelos continuam incompletos; ReaderState não é payload de modelo.
