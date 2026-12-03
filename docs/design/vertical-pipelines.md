# Guia de design: pipelines verticais e legibilidade primeiro

## 1. Intenção

> O código é o próprio blueprint. O esqueleto precisa ser tipado e simulado, não apenas existir. Cada pacote conta uma história completa no seu nível; as transformações trabalham em um Container local até materializar uma saída.

Revisão6. Este guia registra a linguagem de programação solicitada pelo dono, reutilizável em outros projetos. O Tavern também está servindo como experimento dessa arquitetura e da colaboração entre agentes. Não converter essa intenção em promessa já medida de desempenho, qualidade ou taxa de acerto.

A prioridade é ler o código e entender o processamento de cima para baixo, como uma conta matemática. Não é aplicar Clean Code, Clean Architecture, DRY ou imutabilidade por obrigação. Uma função grande, composição repetida, literal no parâmetro ou argumento que poderia ser buscado internamente podem ser escolhas deliberadas de legibilidade. Menos linhas, argumentos, arquivos ou níveis não são objetivos isolados.

DTP é referência da intenção, não teto de qualidade. Seus pacotes-deus e inconsistências históricas não precisam ser copiados.

## 2. O código é o próprio blueprint

**Escrever primeiro o projeto real em Python, antes de preencher a lógica.** Criar todos os pacotes, arquivos .py, tipos, Containers, classes, assinaturas e relações entre chamadas. Uma árvore em Markdown não substitui isso, e um documento paralelo não pode virar outra arquitetura concorrente.

O coordenador percorre as capacidades existentes, escreve o esqueleto e permite ao dono navegar/revisar o projeto pelo código. A sequência é:

1. Localizar capacidades, entradas/saídas, autoridades e efeitos nas fontes.
2. Escrever contratos e composições reais no código.
3. Verificar tipagem, imports e consistência dos vínculos.
4. **Simular os runs e interações com fakes tipados**, incluindo caminhos e falhas pertinentes.
5. Corrigir lacunas/contradições descobertas antes de distribuir trabalho.
6. Percorrer o esqueleto com o dono quando a autorização exigir walkthrough. Autonomia explícita pode dispensar essa espera, não a elaboração e o ensaio das fronteiras.
7. Só então delegar preenchimento de métodos ou conjuntos coesos.

Inicialização de Container, ligação de argumentos e composição são estrutura executável legítima do esqueleto. Lógica ainda não implementada fica explícita:

```python
def prepare_prompt(self, *, language: str) -> Self:
    """Lê input; preenche prompt; não faz I/O nem altera os demais campos."""
    raise NotImplementedError("director.prompt.prepare_prompt")
```

Não retornar sucesso vazio para fingir funcionamento. `pass` em função com retorno não-None pode esconder retorno inválido. Ellipsis em Protocol descreve uma interface, não implementação. Mocks/fakes ficam em testes/demos declarados, nunca como fallback silencioso de produção.

Não completar um contrato inventando comportamento só para encaixar a árvore. Uma lacuna precisa ser identificada e resolvida, não escondida atrás de um dicionário genérico.

### 2.1. Retorno ao esqueleto após implementação ou enxame

O processo é um ciclo: **levantar capacidades → escrever/reajustar contratos e composições → ensaiar → implementar/delegar → integrar → confrontar novamente com as fontes**. Um enxame não fecha por definição tudo que faltava. Pode revelar lacunas do levantamento, erros nossos de arquitetura e ambiguidades que não apareceram no ensaio anterior. Isso é uma possibilidade normal do trabalho, não motivo para fingir que o esqueleto estava completo ou aceitar qualquer resultado.

Antes de começar uma sequência de correções, o coordenador distingue:

- **Poucas lacunas locais:** a capacidade e sua autoridade já estão representadas; contratos e composição continuam coerentes. Corrigir/implementar diretamente o trecho e verificar seus consumidores e falhas relevantes.
- **Ausências estruturais numerosas ou acopladas:** faltam capacidades, famílias de processos, ownership, transações, recursos ou ligações entre pacotes. Voltar ao desenho em código. Ampliar o esqueleto e reajustar também o que já existe, em vez de acrescentar métodos avulsos para passar o próximo teste.

Essa decisão depende da extensão e do acoplamento das lacunas, não de uma quota de arquivos, erros de typing ou stubs. Três stubs existentes podem coexistir com domínios inteiros que nem possuem pacote. O inventário deve mostrar capacidades ausentes, não só métodos já escritos.

Ao reajustar, percorrer o fluxo da capacidade de ponta a ponta no seu nível: quem inicia, quais recursos carrega, quem possui estado/draft/lock, que filhos chama, o que cada um recebe/devolve e o que ocorre nas falhas antes/depois de efeitos. Declarar essas relações em tipos, Containers e runs reais. Não completar uma lista de pastas vazias nem adivinhar contratos enquanto se implementam folhas.

Na reconstrução nova autorizada, o código já escrito não é legado obrigatório: pacotes podem ser movidos, divididos, reunidos ou substituídos para recuperar consistência. Atualizar produtores, consumidores, imports, composições e testes juntos; retirar os caminhos substituídos, sem wrappers de compatibilidade, parsers duplos ou aliases para esconder divergências. Ler os arquivos antes de mover/remover e preservar rascunhos úteis. Isso não autoriza alterar o produto original preservado, dados reais, contratos externos retidos ou schemas persistidos sem a decisão aplicável.

Ensaiar o esqueleto reajustado com dados coerentes atravessando as novas ligações, incluindo rejeições, falhas e efeitos relevantes. Comparar os contratos com as fontes/capacidades, não só com testes escritos sob a mesma hipótese. Só depois distribuir outra implementação com ownership exclusivo. Novos enxames são uma ferramenta disponível quando autorizados, não obrigação de inventar trabalho independente ou atingir um número artificial.

Conferir o impacto arquitetural antes de corrigir typing repetidamente: o erro pode denunciar um tipo errado, uma autoridade ausente ou um pacote no lugar errado. Não acumular conversões, parâmetros e métodos sem pensar na composição para tornar o gate verde; isso recria a arquitetura que a reconstrução pretende substituir. Também não redesenhar tudo por um typo isolado.

O coordenador registra o que está implementado, apenas ensaiado, ainda ausente ou divergente. Contagem de agentes, testes passando e percentuais não substituem essa evidência. A programação continua orientada pelo código como blueprint; o registro serve à rastreabilidade, não vira uma arquitetura paralela.

## 3. Tipagem estrita delimita o trabalho dos agentes

O objetivo não é apenas um mypy verde: **reduzir o que o implementador precisa adivinhar**. Quanto mais precisamente o contrato expressa as decisões já tomadas, menor a liberdade acidental de inventar entradas, saídas, estados ou efeitos. A liberdade de implementar o algoritmo permanece dentro dessas fronteiras.

Regras:

- Não usar `Any`, coleções sem parâmetros (`dict`, `list`, `tuple`, `set` em anotações), imports sem tipagem tratados como Any ou supressões para ocultar contratos incompletos.
- Não trocar Any por `object`, `dict[str, object]` ou JsonValue em todo o domínio só para satisfazer a regra superficialmente.
- Usar dataclasses, TypedDict, Protocols, uniões discriminadas, Literal, enums e tipos nominais quando expressarem distinções reais. Não introduzir abstrações cerimoniais sem significado.
- Dicionários são legítimos para mapas de chaves dinâmicas, com chave e valor tipados. Registros de campos conhecidos devem declarar esses campos.
- Domínios fechados de valores e alternativas devem ser representados como tal. Não usar str para escolhas finitas conhecidas por conveniência.
- Distinguir valores que não podem ser confundidos quando isso tiver consequência: identidade/referência, proposta/fato admitido, documento bruto/objeto validado, ausência/etapa não executada, resultado/recibo de efeito.
- Campos e recursos de cada Container são concretos; nenhuma bolsa de valores livres.
- Configurar verificação estrita e tornar falhas visíveis. Não excluir o módulo problemático nem relaxar o gate para obter um resultado verde.

Dados externos ainda não validados podem ter tipo deliberadamente amplo **na fronteira de ingestão**: JSON recursivamente tipado, bytes ou object quando realmente desconhecido. O processamento de admissão produz tipos específicos; essa indeterminação não deve atravessar todos os pacotes. APIs de bibliotecas que retornam Any precisam de fronteira explícita de contenção/validação, não de propagação para nossos contratos.

Tipos não provam tudo: intervalos numéricos, relações entre campos, privacidade, ordem temporal, identidade de objetos, efeitos e combinações dependentes de estado podem exigir pré-condições e validação em runtime. Declarar essas restrições e simular seus vínculos; não fingir que um Literal ou uma dataclass valida automaticamente o mundo.

Inputs ainda sujeitos a rejeição não devem ser falsamente anotados como já admitidos. A força do tipo deve corresponder ao conhecimento efetivo daquela etapa. Casts não podem promover dados desconhecidos a contrato validado sem validação.

## 4. Vocabulário estável e pesquisável

| Nome definido | Papel |
| --- | --- |
| `run.py` e `run(...)` | Entrada pública e composição completa do processamento naquele nível, inclusive async def run |
| `Pipe` | Objeto fluente local; o pacote identifica o domínio |
| `get(initial)` | Factory method com a preparação inicial declarada |
| `Container` | Dataclass tipada, estrutura fixa e preenchimento progressivo |
| `self.container` | Local canônico de todos os intermediários da pipeline |
| Métodos fluentes | Transformam o container e retornam self |
| `materialize(...)` | Terminal que entrega a saída tipada, não self |

Buscar run.py e def run deve revelar onde os processamentos começam. Não proliferar have/start/create para a mesma fábrica ou result/build/finish para o mesmo terminal. Um tipo de domínio chamado CallResult não é um método result() e não precisa perder seu nome descritivo.

`get` não é getter de propriedade: lê-se **Processo recebe tal coisa**, depois **Processo transforma tal coisa**. Pode copiar/normalizar/preparar a entrada conforme contrato; não precisa ser alias de Classe() nem deve esconder carregamento global.

Quando separar ajuda: pipeline.py implementa Pipe; container.py declara Container; contracts.py declara fronteiras públicas. Input/Output são propostas para nomes recorrentes de fronteira, não obrigação de embrulhar todo domínio em objetos vazios. Tipos existentes com significado próprio podem ser a entrada/saída diretamente.

Registrar novos nomes recorrentes para revisão do dono. No projeto atual, `docs/design/vocabulary.md` é o apêndice de nomes definidos e propostas em observação. Verbos como validate, prepare, project, admit e commit devem representar significados consistentes, **não fases obrigatórias para toda pipeline**. Não inventar um framework para padronizar qualquer função.

`__init__.py` identifica/exporta pacote; não lê config, abre conexão, inicializa plugins nem executa processos no import. Não confundir o arquivo com o constructor da classe.

## 5. Container tipado e vazio no constructor

```python
@dataclass
class Container:
    input: Input | None = None
    prompt: PreparedPrompt | None = None
    response: Response | None = None


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe
```

Trecho estrutural: no código real os tipos/imports existem e são verificados. O constructor cria a dataclass vazia de verdade, não atributos apenas anotados e inexistentes. Não usar dict livre, SimpleNamespace, kwargs arbitrário ou atributos dinâmicos como substituto.

Forma fixa; valores progressivos. None inicial é legítimo. Cada método declara campos exigidos, lidos, escritos e preservados. Se None também for saída válida, distinguir essa situação de trabalho não executado. Campo obrigatório não preenchido falha explicitamente, sem fabricar default. A validade de materialize não deve depender de assert removível com Python -O.

Uma instância/container por invocação. Intermediários não ficam dispersos em self.prompt/self.response. Dependências entram por argumentos explícitos ou campos tipados apropriados, não service locator. Não impor nova classe a cada fase, máquina genérica de estados ou imutabilidade para cada resultado.

Materialize devolve o produto do processo; não expõe por padrão o container inteiro. Container não é automaticamente DTO público, prompt ou schema persistido.

## 6. Pacotes verticais em qualquer profundidade útil

Um pacote de processamento é completo: entrada, transformações, estado local e saída observável. Pacotes maiores podem precisar de menores, que também possuem menores. Não limitar a árvore a duas camadas nem criar pacote-deus para manter a sequência junta.

```text
turn/
├── run.py
├── pipeline.py
├── container.py
└── director/
    ├── run.py
    ├── pipeline.py
    ├── container.py
    └── proposal/
        ├── run.py
        ├── container.py
        ├── prompt/
        │   ├── run.py
        │   ├── container.py
        │   └── participants/
        │       ├── run.py
        │       └── container.py
        └── admission/
            ├── run.py
            └── container.py
```

Árvore ilustrativa, não especificação de pacotes obrigatórios. Tipos, assets, mecanismos compartilhados e agrupamentos de namespace não precisam de um processo fictício só para preencher uma quota. Não criar pacote para getter trivial.

Cada run conta a história inteira **do seu nível**. Descer ao filho para entender seus detalhes é desejado. Caçar a continuação do pai em helpers, callbacks ou dispatchers dispersos não é.

O pai possui seus intermediários e resultados dos filhos que integra. O filho tem outro container e recebe inputs/dependências explícitos, não o container inteiro do pai por conveniência. Referências read-only e acesso delimitado ao draft são permitidos; não copiar tudo mecanicamente.

## 7. Parâmetros para leitura e reprodução

Um argumento pode aparecer mesmo quando seria possível buscar seu valor internamente. Pode tornar uma escolha visível, mostrar a origem num container superior ou permitir reproduzir a transformação isolada.

```python
pipe.prepare_prompt(language="pt-BR")
pipe.prepare_prompt(language=parent.container.language)
```

No primeiro caso é uma decisão fixa local; no segundo vem do pai. O código mostra a diferença. No caso real, o tipo/preenchimento do campo do pai precisa estar garantido.

Não remover argumentos para satisfazer uma regra de poucos parâmetros. Não impor redundância em toda função também. A leitura e a fronteira de debug justificam a escolha. Argumentos explícitos e estado interno não podem contradizer silenciosamente o contrato já validado.

## 8. Literais locais; estado distribuído explicitamente

Principalmente no backend lógico, uma escolha fixa usada ali pode ser literal no parâmetro:

```python
pipe.prepare_request(output_tokens=384, response_mode="structured")
```

Valores didáticos, não budgets aprovados para agentes do Tavern. Não extrair automaticamente para MAX_OUTPUT_TOKENS global, Settings, env ou arquivo de configuração. Se não varia nem precisa ser compartilhado, não fingir que é configuração.

Valores de usuário/sessão/ambiente/configuração real/credenciais não são hardcode local. O pacote inicial/composição carrega esse estado e o passa explicitamente aos processamentos internos. Cada filho não consulta env/config nem importa CLIENT/STATE/SETTINGS por conta própria.

**Pacote de nível global não significa variável global.** Dispatcher LLM pode ser comum e receber cliente/config por argumentos, sem singleton importado por todos. Recursos podem ter vida útil de aplicação com ownership explícito; Container de processamento continua por invocação.

Classes, tipos, Protocols, enums e declarações de um formato compartilhado não são estado global carregado. Uma autoridade real de schema usada por consumidores é diferente de hoistar cada literal por estética.

Carregar uma vez e passar explicitamente não significa criar megacontainer inicial e repassá-lo inteiro a todos.

## 9. Helpers: promoção comprovada, não automática

O padrão é o processamento possuir seus detalhes. helpers/ não é camada obrigatória.

- Um consumidor: manter local.
- Dois irmãos realmente precisam da mesma operação/autoridade: considerar o menor nível comum.
- Não subir ao avô/raiz quando o pai basta.
- Dois usos são evidência necessária para compartilhar, **não obrigação de extrair**. Duplicação de composição/detalhe simples pode melhorar a leitura.
- Usos imaginados, semelhança superficial ou promessa futura não justificam abstração.

Dispatcher LLM é candidato legítimo a pacote comum pelos consumidores reais. Isso não manda todos os prompts/modelos/helpers à raiz nem cria exceção para um pacote-deus de prompts.

Duplicação aceitável não cria autoridades divergentes de privacidade, validação, commit ou retry. Política realmente única pode precisar ser compartilhada; isso não implica eliminar toda repetição textual.

## 10. Ordem fixa, materialização e async

A ordem pertence ao código da pipeline. Não projetar flexibilidade para alguém reordenar etapas arbitrariamente. Branches e loops do domínio continuam explícitos no run.

Não inventar motor universal de steps, metaclasses, callbacks de continuação ou coroutine-proxy para impor fluência. O objeto se transforma; o código mostra a sequência.

Materialize fecha o processo. Trabalho preparado/lazy pode executar ali quando esse é seu contrato. Transformações locais também podem acontecer na chamada dos métodos. **O nome não prova que nada aconteceu antes nem autoriza esconder uma fila de efeitos.** Não decretar sem decisão que a árvore inteira é um único grafo lazy disparado pelo pai.

Usar def/async def conforme o trabalho e manter awaits visíveis. Python não encadeia métodos comuns sobre coroutine ainda não aguardada. Um filho pode materializar enquanto o pai ainda está em construção, com sequência/barreira explícita.

Repetir materialize não é automaticamente seguro: declarar consumo único, reutilização de resultado ou a política aplicável. Não repetir inferência paga/commit por inferência do nome.

## 11. Indentação e grupos paralelos

Aprofundar a indentação de continuação comunica sequência/dependência. Alinhar operações comunica ramos do mesmo grupo paralelo quando a execução realmente os agenda assim. Whitespace não cria concorrência; precisa concordar com awaits/TaskGroup/agendamento explícito.

Um ramo paralelo pode conter sequência. Um helper async local expressa isso sem pacote artificial:

```python
async def prepare_optional() -> None:
    await optional.download()
    await optional.process()


async with asyncio.TaskGroup() as group:
    group.create_task(prepare_optional())
    group.create_task(images.download())
```

No compiler do DTP, aop_seq faz download→processamento ao lado de outros trabalhos. Se o ramo adquirir contrato/responsabilidade próprios, pode virar subpipeline. No transcribe, algumas transformações são imediatas; uploads/registros são enfileirados para arun/gather. São referências de leitura, não implementação universal.

Independência é semântica, não só campos diferentes. Escritas em campos/subobjetos de ownership exclusivo são permitidas; writers no mesmo estado canônico não. Integrar deterministicamente, não por ordem de conclusão. Cancelamento não desfaz efeitos externos nem vira sucesso. TaskGroup/gather/ordered_parallel têm políticas diferentes.

Preservar indentação semântica com exceções mínimas/localizadas ao formatter; não desligar Ruff globalmente nem achatar toda cadeia automaticamente.

## 12. Simular o esqueleto, não só compilar suas assinaturas

Um monte de .py vazios que passa no typechecker não demonstra que o projeto se encaixa. O esqueleto deve ser ensaiado pelas mesmas entradas e composições que a implementação usará.

- Usar fakes tipados que respeitem a assinatura e preencham campos coerentes com as pré/pós-condições. Não usar mocks permissivos que aceitam qualquer atributo/argumento e escondem contratos errados.
- Exercitar **runs reais**, trocando as folhas/fronteiras ainda não implementadas, sem reescrever a orquestração dentro do teste.
- Acompanhar dados significativos cruzando transformações e pacotes, não apenas contar chamadas ou comparar uma constante fabricada.
- Verificar resultados, campos preservados/alterados, ordem necessária, handoffs, branches e efeitos declarados. Simular falhas/cancelamento/publicação onde fizerem diferença.
- Quando houver concorrência, verificar a independência pretendida e a barreira antes de consumir resultados; um grupo apenas desenhado com indentação não basta.
- Mostrar casos que o contrato rejeita quando isso esclarecer uma distinção importante, inclusive verificações estáticas negativas proporcionais. Não deixar fixtures propositalmente inválidas misturadas como código de produção.
- Registrar quais ligações foram simuladas, com que premissas e quais ainda não foram. O ledger não pode se verificar apenas contra ele mesmo.

Fakes são respostas sintéticas, não algoritmos de produção escondidos. Um fake que devolve sempre um resultado desconectado do input pode tornar o teste vacuamente verde. Uma fixture que contradiz o estado produzido pela etapa anterior não é um ensaio válido.

Código e teste podem compartilhar a mesma interpretação errada, inclusive quando escritos pelo mesmo agente. Confrontar expectativas com fontes e contratos de consumo; observar os handoffs reais e usar comparação independente onde ela for pertinente. Mais testes sob a mesma hipótese não corrigem a hipótese. Corrigir a fixture quando ela estiver errada, sem afrouxar a implementação correta para acomodá-la.

Simulação estrutural não prova correção da lógica futura, segurança semântica, equivalência funcional ou qualidade narrativa. A implementação posterior precisa satisfazer os mesmos contratos e ser verificada com os componentes reais.

## 13. Testar pacotes e trechos, não cumprir quota de unit tests

A fronteira natural é o pacote/processamento que faz sentido observar: conhecemos sua entrada, saída, sequência e efeitos. Selecionar testes por risco, dúvida e contrato; não criar um teste para todo método nem tratar cobertura numérica como prova de qualidade.

É útil testar um pacote inteiro, mockar apenas um filho fora da investigação, descer ao filho onde o erro está ou exercitar a composição real quando o risco está na ligação entre pacotes.

Também é útil começar na metade: preparar um Container/fixture válido naquela etapa e executar só o trecho suspeito. Declarar campos preenchidos, relações entre eles e pré-condições. Não preencher com sucesso fictício nem um estado que a pipeline real nunca poderia produzir. A fixture pode vir de execução sintética anterior ou construção explícita conferida contra o contrato.

Isso não cria um mecanismo de produção para reordenar etapas. O run segue sendo a ordem. Isolamento vem dos contratos locais, não de um dispatcher universal de fases.

Testes pequenos de parser, cálculo, edge case ou concorrência continuam úteis; não são proibidos nem obrigatórios por método. Mocks de todos os filhos não verificam os filhos reais. Sucesso, erro/cancelamento e integração têm evidência proporcional ao risco, sem matriz burocrática para toda função trivial.

## 14. Delegar o preenchimento depois do ensaio

Um agente pode receber um método ou conjunto coeso, em vez de 'invente toda a lógica do Director'. Recebe:

- Assinatura, tipos, inputs/outputs e dependências.
- Container com campos lidos, exigidos, escritos e preservados.
- Efeitos permitidos/proibidos, falhas, cancelamento e invariantes relevantes.
- Fixtures/simulações e oráculos do pacote/trecho pertinente.
- Arquivos/métodos sob seu ownership, sem permissão para redesenhar contratos consumidos.

`-> Self` sozinho não basta: os campos do container também são inputs/outputs. O agente não deve reconstruir o sistema inteiro para descobrir o contrato local. Se faltar informação ou o contrato for impossível, aponta a lacuna ao coordenador em vez de inventar comportamento.

Enxames de50–100agentes podem ser úteis quando autorizados e houver trabalho realmente independente. Exigem contratos/simulações de qualidade e integração controlada; não são quota, garantia de conclusão ou promessa de escala/desempenho. Métodos acoplados podem exigir tarefa coesa. Evitar edições simultâneas no mesmo arquivo: ownership exclusivo, cópias isoladas ou patches integrados contra revisão conhecida. Novas ondas seguem o ciclo da seção2.1, não o preenchimento automático de toda lacuna reportada.

Mais precisão deve reduzir ambiguidade; melhora efetiva da taxa de acerto é hipótese do experimento, a medir. A tipagem não dispensa verificação direta nem integração.

## 15. Aplicação ao Tavern e limites

backend_logic possui processamentos; backend_frontend adapta HTTP/wire/SSE e chama runs públicos, sem duplicar negócio. O lógico não importa o app HTTP. Não impor cegamente detalhes do estilo ao framework frontend.

Preservar: agência humana só no programa; privacidade antes de prompt/output; IDs internos fora da prosa; intenção diferente de resultado físico; autoridades de Director/Character/renderer; locks/drafts/revisão/commit e snapshots com contratos reais; falha pós-commit sem repetição de trabalho; segredos/config server-owned.

Container não é schema persistido. Alteração local de naming não exige migração; alteração persistida/semântica exige versão/histórico e conversão explicitamente autorizada ou rejeição clara, sem parsers duplos/defaults legados. Dados reais/cópias não são fixtures; original preservado.

SDK pode mudar quando aprovado e com consumidores atualizados. Ler contratos de hooks e preservar fases/falhas/ownership; nem todo hook vira TaskGroup. Guia não autoriza providers/OAuth/Git/publicação/migração nem retoma automaticamente roadmap pausado.

## 16. Evolução e checklist

Origem: DTP al4xdev/dtp, commit1756ce4c5dd5636630b886ee65de1cef2ae990f0, compiler/endpoint.py e transcribe_mp4/endpoint.py. Endpoint/have/arun são nomes históricos, não convenções novas. O checkout temporário não é dependência do guia.

r3 consolidou get/materialize/self.container, literais locais, parâmetros legíveis e código como blueprint; r4 acrescentou testes por pacote/trecho; r5 explicita **tipagem estrita como delimitação de liberdade e simulação das interações antes do enxame**, além do vocabulário revisável. r6 explicita o ciclo de retorno ao esqueleto: lacunas locais permitem correções diretas, ausências estruturais exigem ampliação/reajuste coerente antes de nova implementação; registra reorganização livre dos pacotes novos, erro correlacionado entre código/teste e novas ondas após ensaio.

Planos/rascunhos anteriores precisam ser alinhados; código já escrito não obriga conservar arquitetura. Evidência histórica permanece, sem reescrever documentos fechados para fingir conformidade passada.

Checklist:

- O projeto é navegável por arquivos, tipos e chamadas reais antes da lógica?
- Cada run mostra sua história sem achatar as dos filhos?
- O vocabulário é consistente e novos nomes estão documentados para revisão?
- Container existe vazio no constructor, com campos precisos e intermediários locais?
- Não escondi conhecimento de domínio em Any, coleções vagas ou casts?
- Tipos distinguem alternativas reais e pré-condições complementam o que eles não provam?
- Parâmetros/literais mostram decisões/origens, sem globals artificiais ou megacontainer?
- Compartilhamento tem consumidores reais e melhora a leitura?
- Indentação, efeitos, awaits e barreiras contam a mesma história?
- Os runs foram ensaiados com fakes tipados e dados coerentes entre pacotes?
- Consigo isolar um pacote/trecho e preparar estado intermediário válido?
- Um agente entende seu método sem inventar arquitetura ou reconstruir o sistema?
- O levantamento mostrou uma lacuna local ou a necessidade de ampliar/reajustar o esqueleto?
- Reorganizei produtores e consumidores juntos, sem tratar código novo como legado obrigatório?
- Confrontei fontes/capacidades ausentes, em vez de apenas corrigir typing até os testes ficarem verdes?
- Não confundi tipagem/simulação com produto pronto nem hipótese com ganho medido?

**Resumo: escrever, tipar e ensaiar o projeto em Python; revisar suas fronteiras; só depois preencher as transformações. Retornar ao esqueleto quando as lacunas forem estruturais. O código é o blueprint, não uma promessa de blueprint futuro.**