---
name: codex-oauth-replay
description: Plan finite Codex OAuth Tavern tests and replay recorded payloads through the running backend with server-side curl, explicit consent and quota stops.
---

# Codex OAuth: replay de payload real

Use para solicitar Codex como alternativa explícita para **testes do Tavern** quando a API
usual estiver indisponível. Leia `docs/providers/codex-oauth.md`. Plugin fonte:
`../alex-tavern-plugins/plugins/codex_oauth/`; ID `codex-oauth`, provider `codex_oauth`.
Isso não troca o modelo/provider do harness DSH nem permite continuar o agente após esgotar
sua quota. Não substitui silenciosamente o default operacional Grok do dono.

**Status: 0.1.1 instalado; login humano do dono reutilizado e uma confirmação curl do
payload original passou após corrigir a extração de itens concluídos.** Evidência e limites
em `docs/providers/codex-oauth.md`; quota/billing, refresh real e qualidade geral não foram
estabelecidos. A skill não herda resultados reais do Grok. Os comandos abaixo exigem plugin instalado/ativo, autorização específica e
fonte Codex real; não os execute como probe para descobrir se funciona. O plano 97 não
autoriza login ou geração real.

## Consentimento e parada

- Obtenha autorização explícita para provider/model, fontes, variantes e **quantidade finita**
  de chamadas lógicas e tentativas físicas permitidas, incluindo eventual recuperação de auth.
  Instalar/ativar/reiniciar, selecionar provider, login, refresh real e produzir fonte nova são
  operações separadas. Login não autoriza inferência ilimitada; a indisponibilidade da API
  original não autoriza fallback automático. Confirme plugin/version/hash e configuração
  **redigida**, sem mutá-los nem gerar turno de conectividade.
- Para execução noturna, o dono pode **pré-autorizar um lote finito** antes de dormir:
  condição de usar Codex se a API de testes ficar indisponível, provider/model, criação de
  fontes, variantes, limite total de tentativas e eventual seleção no Tavern. Execute sem
  pedir novamente somente dentro desse escopo; registre a troca, não altere o harness e
  pare ao atingir o limite ou falhar quota/auth. A preferência por Codex não substitui esse
  orçamento de experimento, e a skill não é um scheduler nem reserva quota.
- O login SIWC usa registro dinâmico, PKCE/state/nonce, OIDC verificado e scopes concedidos,
  incluindo `chatgpt.tokens.use.direct`. O navegador de consentimento precisa estar no
  **host do backend** para alcançar seu callback `127.0.0.1`. Browser remoto/telefone, login
  headless ou dispositivo não são alternativas implementadas. Não importe autenticação do CLI.
- Backend ativo é o único dono do grant e da rotação. Não boote outro runtime sobre storage
  live, leia arquivos de grant, copie/exporte/importe credenciais ou peça token humano. Nunca
  ponha OAuth em argv, env, arquivos de evidência, clipboard, chat ou logs. Curl recebe secrets
  somente via **stdin dentro do dono**. `/bootstrap` é controle local, não OAuth; o handshake
  da CLI fica em memória. Não construa um curl autenticado na máquina do agente.
- Quota/entitlement/billing são **desconhecidos** até evidência autorizada. Metadados oficiais
  e telas de uso são observações, não garantia de mesma quota do Codex nativo ou uso incluído.
  HTTP 200, login válido ou contadores iguais não provam franquia. Sem top-up, API key, proxy,
  backend-api privado, outro endpoint ou troca silenciosa de provider.
- Pare novos dispatches por erro de quota ou auth; registre tentativas já em voo e aguarde sua
  contabilização. Não repita geração, aguarde reset ou reconecte automaticamente. Inclua erros
  SSE `subscription_sharing_usage_limit_exceeded` / `subscription_sharing_usage_unavailable`,
  mesmo após deltas de texto. Recuperação de auth é limitada a no máximo uma por chamada
  lógica e só pode ocorrer se implementada, testada e explicitamente incluída no limite
  autorizado; falha terminal aborta. Não contorne a parada com novo lote.

## Extração: sem inferência

Replay normal preserva **provider/model/endpoint da fonte**. Só use fonte `codex_oauth`
produzida pelo builder final e modelo ainda disponível para essa conta. Não há override
para transformar uma gravação Grok em Codex. Comparação cross-provider exige autorização
própria e **fonte nova explícita**, construída pelo builder canônico para o provider alvo,
com projeções de privacidade/agency, contexto, ordem e schema de produção. Não reencaminhe
payload Grok já adaptado nem invente um conversor de logs. Se não existe fonte Codex,
peça autorização para produzi-la; a criação pode gastar várias chamadas e deve ser contada.

Após verificar os pré-requisitos, confirme URL/IDs reais; abaixo são exemplos. Fish,
dependências já instaladas, sem sync incidental:

```fish
set app_url http://127.0.0.1:8889
set sid ID_REAL_DA_SESSAO
set agent NOME_EXATO_DO_REGISTRO
set turn NUMERO_REAL_DO_TURNO
uv run --no-sync python -m tools.replay_call \
  --app-url "$app_url" --session-id "$sid" --agent "$agent" \
  --turn-number "$turn" --occurrence -1 --extract-only \
  --output .dumps/replays/codex/source.json
```

Descubra nomes/turnos via `inspect_debug_log(session_id=..., limit=1000)`; não presuma
fixtures dos exemplos Grok. `replay_extract_call` extrai sem inferência; a CLI consulta o
dono HTTP sem importar grant local. Use sessão experimental limitada e schema/log atuais;
fonte ausente/incompatível, payload ausente ou limite de 1000 registros impede o experimento.
`tools.replay_session` testa igualdade determinística, não qualidade probabilística.

Preserve session/turn/agent, provider/model, attempt, request.payload, contexto em sua ordem,
response_format/provider_options, schema completo (incluindo name/strict em text.format),
versões core/plugin e resposta registrada. Hashes de payload/schema são semânticos, não bytes
HTTP. `.dumps` é privada, local e gitignored, mas contém ficção sensível; não publicar.
Escolha caminhos novos por operação, nunca `.data/` ou sobrescrita de evidência.

## Pré-registro antes da primeira chamada

Escreva `.dumps/replays/codex/preregister.md` com:

1. Autorizações, limite total de chamadas lógicas/físicas, fonte/hashes, provider/model,
   versões, defeito/mecanismo, métrica binária e critérios de infraestrutura/quota/auth.
2. Variantes A/B e **único fator** alterado, replace/append exatos e posição. Fixe contexto,
   schema, políticas e capacidades. SIWC aceita developer/instructions, não system explícito;
   confira a posição real adaptada, apesar do nome histórico `--append-to-system`.
3. Três ou quatro draws por variante **somente se cabem na autorização**, regra de decisão e
   parada. Um smoke de quatro fixtures exige autorização para seu total, não autorização
   implícita por fixture. Isolar defeito vem antes da bateria completa.
4. Regra de contagem: respostas válidas com defeito / draws planejadas; separar schema,
   transporte/auth/quota e draws não executadas. Não descarte falhas nem redefina o limiar.
5. Limites locais e ausência de budget remoto: `max_output_tokens` é **não suportado**;
   não use `--max-tokens` para Codex, nem trate omissão silenciosa como budget preservado.
   Timeout/captura/cancelamento/tokenização locais não limitam geração ou cobrança remota.
   Se o teste precisa de cap remoto, aborte por capacidade incompatível.

Os draws descrevem essas fixtures, não qualidade geral, segurança universal, robustez,
billing ou refresh real. Mudança destinada ao produto exige fonte do **builder final**;
editar gravação antiga não demonstra equivalência ao builder. Não iniciar bateria concorrente
sem controle de dispatch/parada de quota validado; reporte chamadas em voo separadamente.

## Execução curl dentro do dono

Somente após consentimento, pré-registro e testes da fronteira Codex. Exemplo de quatro draws,
não autorização de quatro draws:

```fish
uv run --no-sync python -m tools.replay_call \
  --app-url "$app_url" --session-id "$sid" --agent "$agent" \
  --turn-number "$turn" --occurrence -1 --execute --transport curl --runs 4 \
  --output .dumps/replays/codex/baseline.json

# Só executar variante se autorizada e nenhum critério de parada tiver ocorrido.
uv run --no-sync python -m tools.replay_call \
  --app-url "$app_url" --session-id "$sid" --agent "$agent" \
  --turn-number "$turn" --occurrence -1 --execute --transport curl --runs 4 \
  --replace-old 'Passagem exata da fonte.' --replace-new 'Passagem pre-registrada.' \
  --output .dumps/replays/codex/variant.json
```

MCP `replay_llm_call` com `transport="curl"` também deve encaminhar ao dono HTTP, nunca
carregar OAuth local. Não reconstruir Chat Completions para Responses nem adaptar duas vezes.
Verifique diff/hashes de request.payload e schema antes de interpretar outputs; append deve
ficar no corpo de instruções na posição validada, sem duplicação da instrução de schema.
`--transport http` é replay normal, não evidência da fronteira experimental curl-first.

## Transporte, validação e evidência

Requisitos a verificar, **não capacidades medidas nesta entrega documental**:

- Dono executa `curl --disable --config -` sem shell, credenciais somente em stdin,
  destino fixo do adapter, sem URLs/flags arbitrários, redirects, verbose/trace ou retries
  curl. Ambiente sem proxy/grant; captura e timeout locais finitos, cancelamento encerra
  subprocesso e stderr bruto não é devolvido. Confirme valores efetivos e testes antes do live.
- Payload SIWC usa Responses público com `stream=true`, `store=false`, contexto completo e
  developer/instructions. SSE precisa de `response.completed`, texto final não vazio,
  ausência de refusal/error/incomplete e JSON estrito/schema local completo. Nunca aceitar
  apenas deltas, HTTP 200 ou texto aproximado após truncamento.
- Evidência append-only por tentativa deve incluir session/turn/agent, operation_id,
  provider/model, payload redigido, hashes, duração/usage e erro. Nenhum header/token/identidade
  sensível é necessário. Sem retry silencioso de geração ou fallback; contabilize chamadas
  físicas de recuperação autorizada e não afirme refresh real a partir de mocks.
- Leia debug depois e confira estado/revisão/história antes/depois: replay não deve persistir
  mudanças do mundo, apenas evidência. Reporte cada draw, falhas técnicas, não executadas,
  versões/hashes, paths privados e limitações. Mocks/SSE sintético não são inferência real.
- Metadados de uso/quota, quando oficialmente disponíveis e autorizados, são evidência com
  horário/limitações; não provam bucket compartilhado com Codex, inclusão ou ausência de custo.

A conclusão deve separar implementação, testes offline e piloto live. Sem resultados,
mantenha o estado pending e devolva a dependência ao dono, sem login, probe ou publicação.
