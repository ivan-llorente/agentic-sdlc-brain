# Memoria local · HTTP v2

Un proceso por proyecto y directorio privado, con el mismo origen y credenciales que v1. El servidor fija el ámbito. El cliente no elige proyecto ni identidad en el cuerpo. Los UUID de las decisiones confirmadas de v1 se leen como fichas de tipo reservado `decision`. Sus atributos y transiciones se mantienen en v1. Proponer una ficha o un enlace no cambia la decisión original. Ninguna operación crea una regla ni ejecuta contenido del catálogo.

Respuesta correcta HTTP 200 con `schema: 2`, `project` y los campos indicados. Los clientes deben comprobar la versión y el proyecto, tratar textos como datos y consultar el catálogo al abrir y actualizar. Una consulta fallida no equivale a una lista vacía.

| Ruta | Permiso y resultado |
|---|---|
| GET /v2/catalog | Ambos. Versión vigente, conceptos, relaciones, fuente y capacidades. Usar `?version=1` para recuperar una publicación concreta. |
| POST /v2/catalog | Revisor local. Publica el cambio completo o nada. Devuelve la nueva versión. |
| GET /v2/items | Ambos. Lista de fichas confirmadas, incluidas las decisiones v1. |
| GET /v2/items?id=UUID | Ambos. Devuelve `item` y `links`. Cada vínculo indica `direction` (out/in), identificadores, revisiones, catálogo, fuente y ficha del otro extremo en `other`. |
| POST /v2/items | Ambos. Propone una ficha con `type`, `title`, `values` y `source`. |
| POST /v2/batches | Ambos. Propone un lote íntegro de altas y devuelve su recibo. |
| POST /v2/links | Ambos. Propone un vínculo con `type`, `origin`, `target` y `source`. Cada extremo es un objeto con `id` y `revision` confirmados. |
| POST /v2/get | Ambos. Lee por clave o por selector explícito de ficha única. |
| POST /v2/context | Ambos. Lectura desde objetos de la tarea en dos pasos. Admite también un [acceso limitado opcional](#acceso-limitado-a-una-tarea). |
| POST /v2/moves | Ambos. Propone un cambio de ubicación para una única ficha visible. |
| GET /v2/locations?id=UUID | Ambos. Devuelve `id` y la secuencia confirmada `locations` de la ficha visible. |
| GET /v2/pending | Revisor. Devuelve las propuestas visibles de fichas y vínculos en `items` y los traslados en `moves`. |
| POST /v2/review | Revisor. Envía `id`, `revision` y `state`. De pending a confirmed o dismissed. De confirmed a withdrawn. |

Cada POST de escritura v2 incluye `version` entera del catálogo observado y un `request_id` único de 1–64 caracteres ASCII (letras, cifras, guion o guion bajo). Reintentar una operación incierta con exactamente la misma clave y datos devuelve el recibo original para ese rol. Consultar de nuevo para conocer el estado vigente. Cada intento aceptado registra rol, clave, fecha y si fue repetido. El recibo no incluye contenido de la ficha. No se registran intentos denegados en esta versión. Una clave reutilizada con datos distintos o una versión obsoleta devuelve 409. Las propuestas y revisiones devuelven id, revision y state. La evidencia declarada se expresa en source (1–300 caracteres con versión o referencia) y no se verifica externamente.

## Consultar el contexto de una tarea

Ambos roles pueden leer con `POST /v2/context`. El cliente proyecta la tarea a entre 1 y 16 selectores de objetos en el proyecto activo. El servicio no necesita el enunciado ni guarda las consultas. Para el catálogo del ejemplo inferior se puede enviar este cuerpo.

    {"subjects":[{"type":"window","values":{"zone":"UTC"}}]}

Para cada selector usar solo `id`, o `type` con `title`, propiedades en `values` o ambos. Las condiciones se combinan por igualdad exacta, respetan los tipos del catálogo y permiten omitir campos requeridos al crear la ficha. Un valor desconocido no satisface una condición. No hay inferencia.

1. Enviar el cuerpo sin cabecera de contexto. Verificar proyecto y esquema. Se devuelve únicamente una huella `snapshot` junto a esos metadatos.
2. Repetir el mismo cuerpo con `X-Context-Snapshot` igual a la huella. Se recalculan ambos extremos y vínculos desde la vista confirmada. Si cambió el resultado o el catálogo, o se detectó una escritura concurrente durante la lectura, se devuelve 409 sin contenido. Descartar el contexto y empezar de nuevo. La huella no concede acceso.
3. En éxito, `version` del catálogo, `depth` 1 y `results` en orden. Cada resultado indica `status`. En `linked` o `no_visible_links` incluye la ficha y los vínculos como en items. En `ambiguous` incluye candidatos visibles sin cuerpo ni conexiones. En `unresolved` solo el estado. Ninguno certifica cobertura completa. Revalidar si se aplaza el uso. Una retirada posterior al último control no borra lo entregado.

La consulta hace dos lecturas del entorno visible. Para atributos inspecciona el conjunto del tipo. Evaluar coste, volumen y permisos antes de ampliar el piloto.

### Acceso limitado a una tarea

Solo la persona que controla el proceso local puede habilitar este acceso. Está desactivado al arrancar desde la terminal. Un anfitrión de confianza puede usar el argumento opcional `configure_context` de `server.serve_local`. El anfitrión elige la ficha de partida, los vínculos y las fichas del otro extremo que ha revisado. Cada referencia es un diccionario con solo `id` (UUID) y `revision` (entero). El permiso cubre el contenido completo de cada revisión, incluidos sus valores, fuente y metadatos de lectura. Revisar también los literales que puedan mencionar otros recursos.

```python
from server import serve_local

selector = {"type": "operation", "values": {"repo": "org/shop", "method": "GET", "path": "/basket"}}

def configure(grants):
    # operation, link y decision son referencias que el anfitrión ya ha verificado.
    token = grants.issue(selector, operation, links=[link], neighbors=[decision])
    # El anfitrión implementa la entrega privada y conserva la función de retirada.
    register_reader(token, lambda: grants.revoke(token))

serve_local("example", data_dir, port, ui_dir, configure_context=configure)
```

Entregar al receptor únicamente el nuevo Bearer y el selector. Proteger los ficheros del proceso, en particular `client.json`, y la URL de revisión. Cualquier titular de las credenciales ordinarias conserva sus permisos previos. El servidor guarda en memoria la concesión y una huella del secreto. No hay emisión por HTTP, renovación automática ni comprobación de identidad o rol. Al reiniciar se pierden las concesiones.

El receptor usa los dos pasos anteriores con `{"subjects": [selector]}` y la ruta exacta `POST /v2/context`. Se exige un único selector de tipo y valores no vacíos, con igualdad de campos, valores y tipos. Sin títulos, consultas por UUID, fechas ni parámetros. Otra operación de la API, una concesión retirada o un selector distinto devuelven 401. El receptor no necesita ni puede leer el catálogo con esta credencial.

En cada paso se comprueban proyecto, concesión y revisiones confirmadas. La huella incluye la versión vigente del catálogo y solo el resultado autorizado. Una raíz ausente, desactualizada o que ya no coincide da `unresolved`. Solo se entrega un vínculo si también se permiten y siguen vigentes las dos revisiones que conecta. Las fichas con ubicación separada o traslado pendiente quedan fuera. Sin vínculos admisibles se devuelve `no_visible_links`. Otra ficha que coincida con el selector queda fuera de la búsqueda. Un cambio en el resultado entre pasos invalida la huella con 409.

Para reducir el acceso, revocar la credencial y emitir otra. El servidor vuelve a comprobar la concesión justo antes de iniciar la respuesta de éxito. Una retirada posterior a esa comprobación puede coincidir con una entrega en curso. No se recuperan copias ya entregadas. Este ensayo local no protege frente al acceso directo al proceso o al disco, ni garantiza aislamiento de tiempos de respuesta o de conflictos por escrituras concurrentes. El [ejemplo ejecutable](test_context_access.py) usa HTTP local y datos sintéticos.

## Ejemplo de publicación sobre el catálogo inicial

```json
{
  "version": 1, "request_id": "example-1", "source": "Glosario v1",
  "concepts": [{
    "id": "window", "label": "Ventana", "description": "Intervalo para mantenimiento",
    "properties": [{"id":"zone","label":"Zona horaria","primitive":"string","required":true}]
  }],
  "relations": [{
    "id":"limits","label":"limita","inverse":"está limitada por",
    "description":"Restringe el horario permitido","origin":"decision","target":"window"
  }]
}
```

Las dos listas se envían siempre. Una puede estar vacía. Se mezclan por identificador estable con la publicación anterior. Reenviar una definición completa para cambiar etiquetas o añadir propiedades opcionales. Un cambio de significado requiere un identificador nuevo. Se rechazan cambios de descripción, extremo, tipo primitivo, obligatoriedad o eliminación de propiedades. No se admiten operadores, referencias externas, permisos ni scripts. Cada propiedad pertenece a su concepto. Los identificadores empiezan por letra minúscula y admiten minúsculas ASCII, dígitos, guion y guion bajo hasta 48 caracteres. Los valores admitidos son texto no vacío de hasta 500 caracteres, enteros seguros para JavaScript y booleanos. Las propiedades opcionales se omiten cuando se desconoce el valor. No se admite null.

Ejemplo de propuesta después de publicar el catálogo anterior.

```json
{"version":2,"request_id":"example-2","type":"window","title":"Mantenimiento de junio","values":{"zone":"UTC"},"source":"Calendario v3"}
```

La confirmación es independiente para cada vínculo y ficha. Una retirada oculta ambos sentidos de los vínculos afectados en lecturas posteriores, incluido el acceso directo. No borra copias ya entregadas. Las etiquetas históricas se recuperan con el número de catálogo de la ficha o vínculo. Las decisiones v1 usan el tipo de la versión inicial.

## Identidad y ubicación

Cuando `capabilities.locations` es true, una ficha nueva puede declarar la propiedad de texto que representa su ubicación y la fecha inicial de vigencia. Con el catálogo anterior se podría registrar una ventana que cambia de zona.

    POST /v2/items
    {"version":2,"request_id":"opening","type":"window","title":"Turno semanal","values":{"zone":"UTC"},"source":"Calendario v4","location":{"field":"zone","valid_from":"2025-03-01T00:00:00Z"}}

Tras confirmar la ficha se puede proponer un traslado con una fuente. Para identificar la ficha se exige el tipo y **todos** sus valores actuales, incluido el ámbito si el catálogo lo representa. Solo cambia el campo indicado. El UUID, la revisión de la ficha, su título original y los extremos de los vínculos permanecen. Cada traslado tiene además su propio UUID y revisión.

    POST /v2/moves
    {"version":2,"request_id":"move-8","source":"Calendario v5","subject":{"type":"window","values":{"zone":"UTC"}},"field":"zone","destination":"CET","valid_from":"2025-03-08T00:00:00Z"}

1. El servidor resuelve una única ficha y guarda su UUID y revisión, el identificador de ubicación anterior y la evidencia. Origen ambiguo o inexistente, destino ya ocupado por otra ficha con los mismos valores o vigencia anterior a la última confirmada producen 409. No se admiten fechas futuras al escribir. La fuente es declarada y el revisor debe contrastarla.
2. El revisor consulta `moves` en `GET /v2/pending`. Comprueba `subject`, `subject_rev`, `previous`, `field`, `destination`, `valid_from` y `source`. Envía a `POST /v2/review` el `id` y la `revision` del traslado, la versión actual del catálogo, un request_id nuevo y el estado `confirmed` o `dismissed`. Se repite la comprobación de ocupación y revisión al confirmar. Si se adelantó otro traslado, descartar la propuesta obsoleta. En el portal, abrir Conocimiento y revisar Traslados pendientes. La propuesta incluye el origen original en `original` y la marca `obsolete` si la base cambió. La consulta de detalle de una ficha con ubicación incluye su lista `locations` en la misma transacción.
3. Mientras esté en discusión, la resolución por atributos del origen devuelve `unresolved` con `reason: verify_location`. Un destino desconocido continúa sin resolver. El acceso por UUID y la lista de fichas conservan los últimos valores confirmados. Al confirmar, `values` refleja la nueva ubicación y `location` identifica la afirmación que la respalda. Dos fichas distintas pueden coincidir por atributos. El contexto devuelve `ambiguous` sin sus vínculos.
4. Cada entrada de `locations` aporta campo, valor, fuente, id, revisión, rol revisor, inicio de vigencia y registro de la confirmación. Rige desde `valid_from` inclusive hasta el inicio de la siguiente ubicación, que queda excluido. En empates prevalece el último traslado de la cadena revisada. Retirar un traslado mediante `withdrawn` invalida la cadena completa y oculta la ficha, su historial y vínculos también en consultas históricas. Se conserva el registro local. No hay reparación automática. Retirar un vínculo solo excluye ese vínculo.

Si una ficha con ubicación declarada intenta ocupar un destino adquirido por traslado confirmado, su confirmación devuelve 409. Si el alta se confirma primero, el traslado incompatible devuelve 409. Las fichas homónimas sin ubicación declarada siguen admitidas y una consulta ambigua se abstiene.

### Dos fechas de consulta

    POST /v2/context
    {"subjects":[{"type":"window","values":{"zone":"CET"}}],"valid_at":"2025-03-09T00:00:00Z","known_at":"2025-03-09T00:00:00Z"}

Ambos campos son opcionales y forman parte de la huella. Usar fecha y hora ISO 8601 con segundos, zona explícita y hasta seis decimales. El servidor normaliza a UTC. `valid_at` selecciona la ubicación vigente entonces. Si se omite usa la última. `known_at` limita las confirmaciones de fichas, decisiones, vínculos y ubicaciones a ese instante inclusive. Si se omite utiliza el conocimiento actual. El servidor establece el instante de confirmación. Una ubicación efectiva el día 8 y propuesta y confirmada el 12 no figura el día 9 con ambos cortes en el 9. Quitando `known_at` se reconstruye el traslado. En todos los casos se aplica la visibilidad actual y se revalidan ambos extremos.

El intervalo de vigencia solo corresponde a la ubicación. Los vínculos y decisiones se filtran por confirmación, sin reconstruir un periodo de aplicabilidad. El catálogo es el vigente. Esta consulta tampoco prueba entrega ni lectura por una persona. `test_locations.py` reproduce la llegada tardía, un intervalo de revisión y una retirada posterior.

**Bases anteriores.** La extensión añade una tabla de ubicación. Conserva los UUID, decisiones, recibos y vínculos. Las fichas sin `location` conservan la lectura por atributos. En el primer traslado confirmado se usa su valor de origen con inicio desconocido (`valid_from: null`). Leer ese valor antes del traslado no acredita su fecha de alta. Antes de migrar, detener el servicio y guardar una copia privada. El servicio anterior ignora los traslados y puede mostrar rutas obsoletas. Para volver a él, usar únicamente la copia previa, conservando la base ampliada para recuperar los cambios.

## Límites

400 indica datos inválidos, 401 credencial inválida, 403 permiso insuficiente, 404 recurso no visible, 409 conflicto y 503 servicio no disponible. Cuerpo JSON hasta 64 KiB. No se admiten claves duplicadas. Sin paginación en este piloto. La autorización se limita al proyecto y al rol local. El revisor es una capacidad de sesión. No acredita identidad humana. Mantener el servicio en loopback y usar únicamente datos de prueba. Hacer copia con el servicio detenido antes de abrir una base anterior. La extensión añade tablas sin editar el historial v1. Al volver al lector v1 el vocabulario queda fuera de su cobertura. Conservar la base ampliada para recuperar v2.

## Consultar por clave declarada

El catálogo anuncia `capabilities.declared_keys`. Al publicar por API de revisión un concepto nuevo, se puede añadir un objeto `identity` como uno de estos dos ejemplos.

```json
{"practice":"writing","owner":"Product","scope":"organization","fields":["code"]}
```

```json
{"practice":"api","owner":"Platform","scope":"repository","repository_field":"repo","fields":["method","pattern"]}
```

Cada componente debe figurar una sola vez en la declaración y corresponder a una propiedad obligatoria del concepto. Para repositorio, el campo adicional es texto obligatorio y queda fuera de los componentes. Organización cubre solo el proyecto del proceso. El propietario y la práctica son metadatos declarados bajo la credencial local de revisión. No acreditan la identidad de un equipo. Al ampliar un tipo, incluir la declaración idéntica. Cambiarla, quitarla, añadirla a un tipo antiguo o mover un componente como si fuera una localización requiere una migración fuera del piloto. Se rechazan conflictos con 409. Se admiten propiedades opcionales adicionales.

`POST /v2/get` es una lectura con las credenciales de cliente o revisión. Ejemplos para dos tipos hipotéticos con las declaraciones anteriores.

```json
{"type":"term","key":{"code":"borrador"}}
```

```json
{"type":"route","repository":"acme/web","key":{"method":"GET","pattern":"/drafts"}}
```

El lector exige todos los componentes por nombre y, exclusivamente para ámbito de repositorio, el identificador de repositorio. Usa las primitivas JSON exactas. Conserva espacios, separadores, mayúsculas y puntos de código de las cadenas. El orden de envío es libre. El tipo, el ámbito y los componentes ordenados según el catálogo forman la dirección. Una solicitud incompleta, con campos adicionales, con primitiva incorrecta o para un tipo sin clave devuelve 400.

La respuesta 200 incluye `project`, `schema`, `version` del catálogo vigente e `item`. La ficha visible añade `key`, `scope`, `repository` (null en organización), `practice` y `owner` a sus datos, UUID, revisión y fuente. Si falta o queda fuera de la vista actual, se devuelve `item: null`. Para tipos sin clave se mantiene la consulta por UUID. No guarda consultas.

Al confirmar, la misma transacción reserva la clave y registra la revisión. Propuestas simultáneas pueden coexistir. Solo una puede confirmarse por clave activa. Una colisión deja la otra pendiente y devuelve 409. Retirar libera la clave. Una nueva propuesta confirmada tiene su propio UUID. Un recibo anterior no restaura la reserva. Esta operación aún no actualiza la ficha por clave.

Antes de publicar la primera clave, detener el servidor y guardar una copia privada. Al publicar se instala en esa transacción una protección de formato en SQLite. El servidor v2 anterior puede leer las fichas compatibles, pero sus intentos de proponer, revisar o publicar sobre esta base fallan con 503. Actualizar el servidor para continuar. Nunca abrir dos servidores a la vez ni restaurar una copia sobre revisiones posteriores. Los clientes HTTP anteriores siguen usando el servidor actualizado. Esta protección de compatibilidad no impide que alguien con acceso directo al archivo lo modifique.

## Origen, cardinalidad y referencias

Si el catálogo anuncia `capabilities.type_profiles`, el revisor puede publicar conceptos con estas declaraciones. Ejemplo completo sobre un catálogo inicial.

```json
{
  "request_id": "profiles-1", "version": 1, "source": "Modelo de ejemplo",
  "concepts": [
    {
      "id": "inventory", "label": "Inventario", "description": "Un inventario por repositorio",
      "origin": "derived",
      "identity": {"practice":"api","owner":"Platform","scope":"repository","repository_field":"repo",
                   "cardinality":"one","fields":[]},
      "properties": [{"id":"repo","label":"Repositorio","primitive":"string","required":true}],
      "references": [{"field":"routes","targets":["route"],"cardinality":"many","by":"name"}]
    },
    {
      "id": "route", "label": "Ruta", "description": "Ruta por método y patrón",
      "origin": "reported", "names": "pattern",
      "identity": {"practice":"api","owner":"Platform","scope":"repository","repository_field":"repo",
                   "cardinality":"many","fields":["method","pattern"]},
      "properties": [
        {"id":"repo","label":"Repositorio","primitive":"string","required":true},
        {"id":"method","label":"Método","primitive":"string","required":true},
        {"id":"pattern","label":"Patrón","primitive":"string","required":true}
      ],
      "references": [{"field":"inventory","targets":["inventory"],"cardinality":"one","by":"key"}]
    }
  ], "relations": []
}
```

- **Origen declarado.** `derived` procede de una derivación, `reported` de una aportación, `accepted` identifica una clase de conocimiento aceptado y `norm` material normativo. Estas etiquetas requieren identidad y son descriptivas. No autorizan sustituciones, confirman fichas ni activan normas. Sin `origin` el origen queda sin declarar. Conservar esa ausencia al actualizar.
- **Identidad.** En `identity`, `many` es el valor predeterminado y exige campos de clave. Solo `one` admite y exige `fields: []`. En este caso el tipo y el ámbito bastan para identificar una única ficha activa. Las propuestas compiten al confirmar. Enviar a `POST /v2/get` el cuerpo `{"type":"inventory","repository":"acme/web","single":true}`. Para organización, omitir `repository`. La respuesta conserva el formato anterior con clave vacía para la ficha única, cardinalidad y origen si se declaró. Enviar `key: {}` o mezclar selectores es inválido.
- **Referencias.** Hasta 32 campos opcionales por tipo, con identificador propio distinto de las propiedades. El campo apunta desde el tipo que lo declara hacia uno de los tipos de `targets`, sin duplicados. Cada tipo destino debe tener identidad declarada en la publicación resultante. Se admiten ciclos. `one` expresa una cita y `many` una lista ordenada. `by: key` usa la identidad del destino. `by: name` exige que cada destino declare en `names` una propiedad de texto obligatoria distinta del identificador del repositorio. Un nombre puede ser ambiguo. Una referencia de organización a un repositorio carece de ámbito y se rechaza. Las lecturas técnicas pueden aportar referencias en un atributo aparte. Las conexiones explícitas entre UUID conservan su propio contrato.
- **Evolución.** Se admiten propiedades opcionales compatibles y referencias opcionales añadidas al final de la lista. El servidor conserva la representación inicial de la identidad aunque el editor explicite el valor predeterminado `many`. Solo explicitarlo es un cambio vacío (400). Conservar origen, identidad, criterio de nombre y campos de referencia ya publicados, incluidos sus destinos y su orden. Para cambiar significado hace falta una migración o un tipo nuevo. Consultar versiones anteriores con `GET /v2/catalog?version=N`. Las capacidades indican el soporte del servidor actual.

Antes de publicar una declaración ampliada, guardar una copia privada con el servicio detenido. El formato protege frente a escrituras v2 de servidores que solo conocen las claves. Estos conservan la lectura de las fichas anteriores. Al retroceder, usar solo lectores compatibles y volver al servidor actualizado antes de escribir. No restaurar una copia sobre cambios posteriores.

## Lotes de propuestas

Si `GET /v2/catalog` anuncia `capabilities.batches`, enviar un documento JSON de hasta 64 KiB a `POST /v2/batches`. Ambos canales autenticados pueden proponer. Ejemplo tras publicar el catálogo de inventario y rutas del apartado anterior.

```json
{
  "version": 2, "request_id": "scan-18",
  "producer": "api-indexer", "source_revision": "a81c92",
  "repository": "acme/web", "observed_at": "2026-03-08T10:15:00Z",
  "work": {"system":"board","id":"T17"},
  "items": [
    {"type":"inventory","title":"Inventario de arquitectura","source":"Manifiesto de servicios",
     "values":{"repo":"acme/web"}},
    {"type":"route","title":"Listar borradores","source":"API v3",
     "values":{"method":"GET","pattern":"/drafts","repo":"acme/web"}},
    {"type":"route","title":"Crear borrador","source":"API v3",
     "values":{"method":"POST","pattern":"/drafts","repo":"acme/web"}}
  ]
}
```

- Una intención por `request_id`, proyecto y canal. Conservar el documento original de forma segura antes del primer envío. `producer` y `source_revision` son declaraciones obligatorias. `work` y `observed_at` son opcionales. Usar fecha ISO con segundos y zona. El Brain convierte a UTC, registra aparte la hora de recepción y asigna el actor local desde la credencial. No se admiten permisos, aprobaciones ni identidad de usuario en el cuerpo.
- Incluir una lista no vacía de propuestas con identidad declarada en el mismo ámbito. Omitir `repository` para organización. Para repositorio, el ID debe coincidir con la propiedad de cada ficha. Cada alta lleva exactamente tipo, título, fuente y valores. Se rechazan claves repetidas dentro del lote, también para fichas únicas. Las propuestas de envíos distintos pueden competir, con control de unicidad al confirmar. No se sobrescriben fichas vigentes. No se admiten citas simbólicas, traslados, sustituciones ni marcas de lectura.
- Usar únicamente datos autorizados. En este canal se rechazan formas comunes de credenciales, correos y conexiones con contraseña. Es un filtro heurístico de los textos recibidos. Puede rechazar ejemplos legítimos y omitir otros secretos. Revisar y minimizar en origen. El almacenamiento local conserva los valores.
- En HTTP 200, además de proyecto y esquema, se devuelve `receipt` con `batch_id`, `request_id`, versión de catálogo, `received_at` e `items` en orden con `position` desde 1, UUID `id` y revisión inicial 1. `replayed` indica si se recuperó un recibo existente. El recibo acredita recepción, incluso si una propuesta fue descartada después. La primera escritura guarda lote, fichas pendientes, procedencia, transiciones y recibo en una transacción. Los reintentos se registran sin crear fichas. Para JSON equivalente se ignora el orden de las propiedades, pero importa el de las fichas.
- HTTP 400 rechaza la petición. Los rechazos del lote incluyen `error: "batch_rejected"`, código `reason` y `position` del elemento o null para el envío completo. Los errores generales de formato pueden preceder a esa validación. HTTP 409 indica catálogo desactualizado o intención reutilizada con otra carga. Conciliar antes de enviar cambios. Si falta respuesta o falla el servicio, repetir el mismo cuerpo en el mismo canal. No generar una clave nueva al reintentar.
- La revisión local ve `batch` en cada ficha pendiente y en el detalle confirmado por UUID. Incluye posición, tamaño, procedencia, actor y ambas fechas cuando constan. Las lecturas ordinarias omiten estos metadatos. Cada decisión de revisión afecta a una ficha. Ni el lote ni la confirmación activan reglas.

Guardar una copia con el servicio detenido antes de usar lotes. Tras el primero, usar el servidor anterior solo para lecturas compatibles. SQLite bloquea las escrituras v2 de fichas, vínculos y revisiones que requieren un escritor actualizado. El servidor previo no presenta la procedencia común. Volver al actual antes de revisar. Actualizar también el portal. La protección de formato no es un control de acceso al archivo.

## Revisión de contenido

Si el catálogo actual anuncia `content_review`, un elemento de `POST /v2/batches` puede añadir `"base":{"id":"UUID de ficha","revision":2}`. Los demás campos siguen siendo la propuesta completa, incluidos título, fuente y valores. Omitir un valor opcional propone eliminarlo. La clave lógica se obtiene de los valores y el ámbito. Debe resolver exactamente al UUID y revisión visibles. Esto protege también ante la reutilización de una clave. La ubicación vigente se conserva. Usar el recorrido de traslados para cambiarla.

El recibo identifica cada **propuesta** en su posición original. El código 400 con `invalid_base` o `base_unavailable` rechaza el lote entero. Repetir la intención inicial devuelve el mismo recibo sin modificar la vigencia. Conservar la clave original para reintentos y crear otra para proponer cambios distintos.

La cuenta revisora ve `changes` en `GET /v2/pending` cuando hay cambios visibles. Cada uno incluye la propuesta, `base`, `current`, la procedencia y `obsolete`. Para decidir, enviar a `POST /v2/review` el id y revisión de la propuesta, su objeto base original, la versión actual del catálogo, un request_id y el estado confirmed o dismissed. Un conflicto (409) exige volver a consultar. Para aplicar cambios distintos hace falta otra propuesta. La aprobación devuelve el UUID estable y la revisión resultante. Descartar conserva la ficha. Las credenciales y facultades del ensayo son locales.

El detalle `GET /v2/items?id=UUID` ofrece al revisor el historial de contenido `history` si hay varias versiones. Cada versión conserva su fuente, catálogo, evidencia, actor, fecha y procedencia disponible. Los vínculos siguen sujetos a las revisiones citadas. El contexto con known_at puede reconstruir el vínculo anterior si ambos extremos y el vínculo siguen autorizados. Para citar la versión nueva, proponer otro vínculo. Retirar oculta también las consultas históricas. Confirmar contenido de tipo norm no crea ni activa una obligación.

Respaldar la base con el servicio detenido antes de abrirla con el servidor nuevo. La migración transaccional conserva los extremos previos y permite varios por UUID. Tras la primera propuesta de cambio, los servidores anteriores quedan limitados a lecturas compatibles. Pueden leer la última ficha y su procedencia, pero desconocen cambios pendientes e historial. Usar el servidor y el portal actualizados para revisar.

## Proponer una retirada por clave

Con `capabilities.withdrawal_review`, un miembro de `POST /v2/batches` puede identificar una ficha vigente mediante tipo y clave exacta. Para el inventario único usar `"single":true` en lugar de `key`. Obtener `base` por lectura previa, tomando UUID y revisión de la ficha vigente. El ámbito lo fija el envío. El ejemplo usa las declaraciones anteriores y una identidad de muestra.

```json
{
  "request_id":"scan-19","version":2,"producer":"api-indexer",
  "source_revision":"cc83ab","repository":"acme/web",
  "items":[{"operation":"withdraw","type":"route",
            "key":{"method":"GET","pattern":"/drafts"},
            "base":{"id":"11c903b5-de41-43ba-a6bd-0fe6443b0ae7","revision":2},
            "reason":"Ruta eliminada del contrato","source":"Revisión 84"}]
}
```

Motivo y fuente son obligatorios, hasta 300 caracteres cada uno. Una ausencia en un inventario incompleto no prueba una retirada. No se infieren cambios por omisión. Las altas, revisiones y retiradas pueden convivir si sus claves son distintas. Un fallo rechaza todo el lote. El recibo identifica propuestas independientes, sin retirar nada.

Solo la cuenta revisora recibe `withdrawals` en `GET /v2/pending` cuando hay propuestas visibles. Revisar la ficha actual, ámbito, base, motivo, procedencia y vínculos visibles. Enviar a `POST /v2/review` los campos `request_id`, `version` del catálogo vigente, `id` y `revision` de la **propuesta**, `base`, `impact` y `state` con valor `withdrawn` o `dismissed`. Copiar la huella opaca `impact` de la bandeja. Al confirmar se revalidan la identidad, revisión, visibilidad y huella de la ficha y sus vínculos en la misma transacción. Un 409 exige volver a consultar. Una base obsoleta de la misma ficha aún visible solo permite descartar.

La confirmación devuelve el UUID de la ficha, revisión siguiente, estado y UUID de propuesta. La clave queda libre para una nueva alta con otro UUID. Se ocultan la ficha y sus vínculos incluso en consultas históricas. El descarte conserva la ficha y devuelve UUID, revisión y estado de la propuesta. Conservar la petición original para recuperar un recibo perdido. El registro privado local conserva evidencia, decisiones y huella. Proteger también la base y sus copias.

Las propuestas no cambian la retirada directa por UUID ya disponible para revisión local. Tras la primera propuesta de retirada, un servidor anterior desconoce la cola y no puede escribir transiciones v2. Volver a la versión compatible para operar.

## Lecturas técnicas completas

`derived_readings` habilita el reemplazo de un conjunto de hechos técnicos mediante `POST /v2/batches`. El cliente de propuestas y la cuenta de revisión carecen de este permiso. El operador del proyecto autoriza una lectura acotada y completa de un productor. Se requieren una credencial propia y una atestación exacta. La misma lectura no debe fragmentarse para superar 64 KiB.

```json
{
  "version": 2, "request_id": "read-2", "producer": "routes",
  "repository": "sample/web", "source_revision": "c2",
  "snapshot": {"type": "route", "complete": true, "generation": 1, "count": 1},
  "items": [
    {"type": "route", "title": "Borradores", "source": "Contrato c2",
     "values": {"repo": "sample/web", "method": "GET", "path": "/drafts"}}
  ]
}
```

El catálogo vigente debe declarar el tipo con identidad de repositorio y `origin: "derived"`. Usar los campos de su definición. Todos los elementos del conjunto son del mismo tipo y repositorio. Rechazar operaciones de revisión, retiradas individuales y claves duplicadas. Aplicar los mismos filtros de contenido de lotes. La generación de partida es 0 para el primer conjunto de ese proyecto, productor, repositorio y tipo. Las siguientes lecturas declaran el número de la última generación aceptada de ese conjunto. Los identificadores de revisión son opacos. Un vacío intencional requiere `items: []`, recuento 0 y la misma evidencia de completitud.

### Permiso local por lectura

Antes de autorizar, contrastar externamente la revisión, el alcance, el número de elementos y el contenido exacto del manifiesto con un informe de lectura completa del productor de confianza. Si se omitieron archivos, faltan permisos o no se dispone del informe, no emitir permiso. La marca acredita la recepción de ese conjunto. La aplicación no verifica la fuente ni deduce completitud de la cantidad.

El operador genera una credencial dedicada con `secrets.token_urlsafe(32)` en Python y la entrega al productor por un canal privado. Usar `Authorization: Bearer` con esa credencial para este envío exclusivamente. Guardar solo la huella SHA-256 hexadecimal minúscula del token ASCII en el permiso. Obtener la huella del contenido revisado de manera independiente, por ejemplo con Python sobre el objeto JSON validado, sin claves duplicadas.

```python
import hashlib, json
canonical = json.dumps(request, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
```

Publicar por sustitución atómica el archivo privado `derived.json` dentro del directorio de datos 0700. Ejemplo de forma con marcadores ficticios.

```json
{"project":"Laboratorio","grants":[
  {"token_sha256":"<64 caracteres hexadecimales>", "producer":"routes",
   "repository":"sample/web", "type":"route", "digest":"<huella de la petición completa>"}
]}
```

Solo una entrada por credencial y ámbito exacto. Retirar la entrada para revocar envíos futuros y recuperaciones de recibos. La autorización se comprueba dentro de la transacción, también al repetir. Si cambia el permiso, para recuperar el mismo recibo el operador debe volver a autorizar la huella exacta. Una rotación no borra material ya recibido. El acceso de lectura sigue siendo para el proyecto completo por credenciales de sesión, que rotan al reiniciar. Este piloto presupone que solo el operador de confianza controla el directorio, servidor y procesos locales. No hay separación entre procesos que comparten ese acceso al disco. No conceder acceso al directorio del servicio a productores externos.

### Resultado, consulta y retorno

- El resultado contiene `receipt` con `id`, `request_id`, `version`, `repository`, `producer`, `type`, `source_revision`, `received_at`, `generation` nueva y `count`. El campo exterior `replayed` distingue recuperación. Tras un corte repetir exactamente la petición y la intención. Una generación superada, intención cambiada o colisión de titular devuelve 409. Un fallo de autorización devuelve 401 o 403. Un lote inválido devuelve 400 sin efecto parcial.
- Las claves que siguen presentes conservan identidad y reciben una revisión de contenido con actor técnico. Las ausentes se retiran y un alta posterior recibe un UUID nuevo. Las fichas gestionadas indican `reading` con el UUID de lectura. El estado interno `confirmed` denota visibilidad de esa evidencia técnica, sin decisión humana simulada ni autoridad normativa. Solo otra lectura autorizada puede cambiarlas o retirarlas. Las propuestas humanas mantienen su recorrido y las claves de otro titular quedan protegidas.
- `GET /v2/readings` devuelve `readings`, la última lectura por conjunto, incluso vacío. Cada registro incluye los campos del recibo salvo `request_id` y `version`, con `integrated` indicando la última revisión integrada conocida o null. El inspector de revisión recibe la misma lista en `pending` si hay lecturas. Una comparación desigual no permite inferir el orden de Git.
- Registrar una integración acreditada mediante `POST /v2/integrations` con permiso de revisión y los campos `version`, `request_id`, `repository`, `source_revision`, `source` y `generation` de partida independiente por repositorio (0 al inicio). Devuelve repositorio, revisión y generación nueva. Guardar el recibo para la siguiente operación. Una integración no modifica lecturas.
- Respaldar la base con el servicio detenido antes de abrirla con el nuevo escritor. Tras la primera lectura, incluso vacía, un servidor anterior desconoce las marcas y no puede escribir transiciones v2. Puede seguir leyendo las fichas visibles sin distinguir esta procedencia. Reanudar con la versión compatible para operar. Quedan pendientes los permisos por recurso y la integración automática con Git.

### Sincronización condicionada a la integración

Con la credencial local de consulta o revisión, `GET /v2/sync?repository=org%2Fweb&producer=contracts&type=route` devuelve en una transacción de lectura los campos habituales `schema`, `project` y los siguientes.

- `scope` repite las tres claves exactas de la consulta. La autorización local abarca el proyecto.
- `integration` es la última marca del repositorio con `source_revision` y `generation`, o `null` si falta.
- `reading` es la última lectura del conjunto con `source_revision`, `generation`, `id`, `count` y `snapshot_sha256` de la petición canónica aceptada, o `null` si falta. Cero fichas es una lectura. La huella permite cotejar el informe privado y no da acceso al recibo.

El productor de principal incluye `snapshot.integration_generation` en la petición de `POST /v2/batches`. Es un entero positivo y forma parte de la autorización exacta. Para un envío nuevo el servicio exige que esa generación y `source_revision` coincidan con la última integración de ese repositorio dentro de la transacción de sustitución. Si falta o cambió la integración devuelve 409, incluso si nadie ha cambiado aún el inventario. Se sigue comprobando por separado la generación de lectura. Retirar o alterar el campo requiere otra autorización. La recuperación de un recibo autorizado de una operación ya aplicada sigue siendo histórica. Volver a consultar ambas marcas antes de interpretar el estado.

Continúan permitidos los lotes independientes sin ese campo y con su propia autorización. No comparan la integración. Evitar autorizar ambos circuitos a la vez sobre el mismo conjunto. El servicio no accede a Git. La acreditación externa y la comprobación de principal corresponden al operador y al cliente. Sin migración de datos. Actualizar primero el servicio. Un servidor anterior no ofrece esta consulta y rechaza el campo adicional. No degradar el envío quitándolo.

## Referencias de una lectura técnica

Comprobar `capabilities.reading_references` en el catálogo actual. El productor autorizado puede añadir `references` a cada elemento de un envío completo por `POST /v2/batches` con `snapshot`. Aplican la misma huella, límites y comprobación humana de completitud. Ejemplo de elemento para el [catálogo de inventario](#origen-cardinalidad-y-referencias).

```json
{
  "type": "inventory", "title": "Inventario", "source": "Informe de rutas",
  "values": {"repo": "acme/web"},
  "references": {"routes": [{"type": "route", "name": "/drafts"}]}
}
```

El mapa de campos pertenece a una revisión concreta. Conservar su forma JSON y literales, incluido el orden de las listas y las repeticiones. Omitir campos en una lectura nueva los deja sin declarar para esa revisión. Una propuesta humana con este atributo se rechaza mientras el revisor carezca de una vista de cambios de referencias. Cada elemento admite hasta 128 punteros en total. Un valor, tipo, cardinalidad o ámbito inválido rechaza el envío entero, incluida la actualización de la marca. `invalid_reference` incluye la posición del elemento desde 1. La comprobación de patrones sensibles se aplica a nombres, claves y trabajo externo.

### Selectores

`one` admite un objeto y `many` una lista. Cada objeto identifica un único tipo entre los declarados en `targets`, excepto para trabajo externo. El ámbito se hereda del repositorio de origen para tipos de repositorio y es el proyecto actual para tipos de organización. No se puede indicar otro repositorio en el objeto.

| Declaración de campo | Ejemplo de valor | Significado |
|---|---|---|
| `by: name` | `{"type":"route","name":"/drafts"}` | Coincidencia exacta de la propiedad `names` del destino. |
| `by: key` | `{"type":"route","key":{"method":"GET","pattern":"/drafts"}}` | Clave completa y tipada. Para una ficha única por ámbito se usa `{"type":"inventory","single":true}`. |
| `by: revision` | `{"type":"route","id":"e210b156-4458-4295-abe7-c7c64b243039","revision":2}` | Cita literal de UUID y revisión. Solo se muestra el destino si esa revisión exacta está vigente y visible. |
| `by: work` | `{"system":"tracker","id":"W-7"}` | Referencia externa en el proyecto y repositorio de origen. Se declara con `targets: []`. Nunca crea una ficha ni consulta el proveedor. |

Un campo de referencia entre fichas puede añadir `"within":["area"]` para restringir la resolución al mismo valor de `area` en ambas fichas. Declarar una lista no vacía de nombres distintos de propiedades de texto obligatorias comunes, excluyendo el campo de repositorio. Al publicar se valida el conjunto completo de tipos. La semántica y el orden de los campos ya publicados están protegidos. Usar otro identificador para cambiar su significado.

### Consultar las referencias salientes

`GET /v2/references?id=UUID` con credencial de proyecto devuelve `schema`, `project`, `origin` y `references`. El origen incluye UUID, revisión, tipo, título, versión del catálogo de la lectura, repositorio, fuente, lectura, productor, revisión de la fuente y momento de recepción. Una ficha técnica vigente sin referencias devuelve una lista vacía. Una ficha retirada, ajena al proyecto o sin lectura técnica devuelve 404. La credencial de productor no habilita esta lectura.

Cada fila aparece en el orden de declaración de los campos, después por posición desde 1. Incluye `direction: out`, `field`, `position`, criterio `by`, literal, repositorio de destino o null y contexto heredado. Se resuelve al leer, en una sola transacción, con el catálogo del origen y las fichas visibles actuales.

- `resolved` incluye `target` con UUID, revisión, fuente y fecha de la revisión visible.
- `unresolved` indica que no se pudo acreditar un destino visible. La consulta puede repetirse tras una lectura posterior. La retirada vuelve a dejar pendiente una referencia. Una nueva ficha con la misma clave puede resolver la referencia simbólica. La cita de revisión conserva su literal y nunca cambia de destino.
- `ambiguous` indica varias coincidencias visibles. Se omiten candidatos y recuentos.
- `external` preserva la clave de trabajo fuera del catálogo.

Los literales son datos autorizados del propio origen. No incluir contenido que su audiencia no deba leer. El piloto da acceso al proyecto completo hasta la rotación de credenciales. La autorización individual por recurso, el recorrido de referencias entrantes y su incorporación al análisis de impacto de retiradas siguen pendientes. El cálculo por nombre examina las fichas visibles del tipo en cada consulta. Medir su coste antes de usarlo con grandes volúmenes.

Respaldar la base con el servicio detenido antes de actualizar. Tras la primera lectura con campos de referencia, el escritor anterior no puede añadir transiciones v2, lecturas ni publicaciones de catálogo. Los clientes anteriores conservan la lectura de fichas y claves, sin mostrar los punteros. Usar el servicio actualizado para escribir y consultar referencias.

## Impacto entre fichas visibles

El catálogo indica `capabilities.around`. La lectura de impacto usa una sola transacción de lectura del proyecto. No amplía el contexto de la tarea ni escribe relaciones nuevas. Ejemplo tras localizar el UUID de una ficha con `get` o `items`.

```http
GET /v2/around?id=00000000-0000-4000-8000-000000000001&depth=2&direction=both&fields=depends,emits
```

| Parámetro | Comportamiento |
|---|---|
| `id` | UUID de ficha visible en su representación canónica, obligatorio. |
| `depth` | 1, 2 o 3. Por defecto 1. |
| `direction` | `out` sigue salidas, `in` busca entradas, `both` permite combinar sentidos. Por defecto `both`. |
| `fields` | Lista de 1 a 32 identificadores distintos separados por comas. Admite tipos de vínculo y nombres de campo de referencia declarados. Si se omite incluye todos. La selección se aplica en todos los saltos. |

La respuesta incluye `schema` 2, `project`, versión actual del catálogo `version`, `id`, `depth`, `direction`, `fields` (lista vacía si se pidieron todos), `items` y `steps`. No usar los datos como instrucciones. El permiso de lectura alcanza todo el proyecto del piloto.

- Cada ficha de `items` aparece una vez a su distancia mínima `distance`. El origen aparece primero con distancia cero. Se entregan UUID, revisión, versión de catálogo, tipo, título y fuente. Si hay clave declarada, se incluye `key` (objeto vacío en el tipo de una sola ficha) y `repository` (null para la organización). Si procede de una lectura técnica, conserva identificador de lectura, productor, revisión de fuente y fecha de recepción. Obtener el contenido completo por UUID cuando haga falta.
- Cada paso de `steps` conserva la relación original (`origin`, `field`, `target` si hay destino resuelto). `direction` describe cómo se recorrió en esta consulta. Por ejemplo, si A requiere B, la búsqueda entrante desde B indica `origin=A`, `target=B`, `direction=in`. La `distance` del paso es la del punto de partida del salto más uno. Un ciclo puede volver a una ficha que ya tenía una distancia menor. Cada vínculo o posición declarada se cita una sola vez.
- Un paso `link` identifica un vínculo confirmado con UUID, revisión, versión de catálogo, etiqueta actual del catálogo y fuente. Se exigen las revisiones vigentes de ambos extremos. Un paso `reference` lleva la evidencia de [referencias salientes](#consultar-las-referencias-salientes), incluido el sentido declarado `out` dentro de esa evidencia. La lista conserva su campo y posición originales incluso si se llega desde la ficha citada. Solo se expanden coincidencias visibles inequívocas. Una referencia pendiente o ambigua se muestra desde su origen sin inventar un destino.
- Dos fichas que citan el mismo trabajo externo, en el mismo repositorio del proyecto y con iguales sistema e identificador, quedan a dos saltos por ese trabajo con `both`. Se informa una salida y una entrada. El trabajo no es una ficha. Con `out` la búsqueda se detiene al encontrar la referencia externa. La coincidencia no demuestra una dependencia dirigida entre las fichas.

Una respuesta con `steps` vacío solo describe conexiones visibles con estos filtros. Una consulta correcta cubre la profundidad solicitada dentro de los datos visibles. No promete haber encontrado todo el impacto real. La respuesta 400 indica parámetros inválidos (incluido un campo desconocido), 404 indica ficha no disponible y 401 indica falta de credencial válida.

**Límites del piloto.** Se admiten hasta 128 vértices (incluidos origen y trabajos externos) y 256 pasos. Si se necesitan entradas, se construye un índice temporal de las referencias sobre un máximo de 512 fichas visibles con declaraciones almacenadas y 4096 referencias antes del filtro de campos. Superar un límite produce HTTP 422 con `error=around_limit`, sin resultados parciales. Para el límite de recorrido acotar campos o profundidad. Para el índice de entradas, reducir profundidad puede no ayudar. Solo si la tarea lo permite, escoger `out` y dejar expresamente pendiente el impacto entrante. Antes de ampliar el piloto medir el coste de lectura por nombre, la construcción del índice y los permisos por recurso.

La operación no introduce migraciones. Un servicio anterior puede seguir funcionando con la misma base dentro de los límites ya documentados para lecturas técnicas, pero carece de esta operación. Verificar la capacidad antes de depender de ella.

## Selección estructurada de fichas

Si el catálogo anuncia `capabilities.find`, enviar `POST /v2/find` con credencial de consulta o revisión, sin parámetros en la URL. Es una lectura del proyecto local en una sola transacción. Acepta un objeto JSON UTF-8 de hasta 64 KiB. No registra el cuerpo ni modifica la base. El permiso de lectura sigue siendo para todo el proyecto del piloto.

Ejemplo para un catálogo que declara `routes` como referencias múltiples por nombre.

```json
{
  "types": ["service"],
  "repositories": ["norte"],
  "where": [{"field": "routes", "holds": {"type": "route", "name": "/drafts"}}],
  "limit": 20
}
```

| Campo | Significado |
|---|---|
| `types` | De 1 a 128 identificadores de tipo distintos. Obligatorio. Incluye cualquier tipo del catálogo, también `decision` de v1, cuya ficha carece de propiedades declaradas. |
| `repositories` | De 1 a 128 identificadores distintos. Selecciona solo fichas con identidad en uno de esos repositorios. Omitir para abarcar también organización y tipos sin clave declarada. |
| `where` | Hasta 32 condiciones. Cada una tiene `field` y exactamente un operador. Deben cumplirse todas. |
| `about` | Selección por destino declarado en cualquier campo de referencia de la ficha. |
| `limit` | Entero de 1 a 100. Por defecto 20. |

Las listas de tipos y repositorios expresan alternativas dentro de cada lista. Los identificadores y los textos se comparan exactamente, incluidas las mayúsculas. Cada condición debe ser aplicable al menos a un tipo pedido según el catálogo actual. Solo entran en el resultado tipos a los que se puedan aplicar todas. Las condiciones se evalúan sobre los valores visibles vigentes, incluida la ubicación revisada si procede.

- `{"field":"active","is":false}` pide un booleano falso. `{"field":"active","is_not":true}` pide un valor conocido distinto de verdadero. Ambos excluyen ausentes. No hay conversión entre cadenas, enteros y booleanos.
- `{"field":"active","set":true}` exige valor, incluido cero o falso. `{"field":"routes","not_set":true}` pide que falte la declaración o la lista esté vacía. Ambos operadores admiten propiedades y campos de referencia. Un tipo sin ese campo queda fuera incluso con `not_set`.
- `holds` compara un elemento completo de un campo de referencias de cardinalidad `many`. Respeta el formato declarado de nombre, clave, revisión fija o trabajo externo. Las propiedades del catálogo siguen siendo escalares.
- `{"about":{"type":"route"}}` pide al menos una declaración hacia ese tipo. Con `"none":true` pide ninguna. Solo participan tipos cuyo catálogo permita apuntar a ese destino. Un campo de trabajo externo carece de tipo destino.
- `{"about":{"type":"route","literal":{"type":"route","name":"/drafts"},"or_none":true}}` elige fichas que declaran ese literal o ninguna referencia de tipo `route`. Omitir `or_none` exige el literal. La opción `or_none` requiere literal, y `none:true` es incompatible con ambos. Para acotar homónimos, indicar también repositorios y condiciones sobre los campos de contexto del origen.

La consulta opera sobre las **declaraciones** de la revisión visible, incluidos destinos tardíos, ambiguos o retirados. No sigue enlaces revisados ni supone que el destino existe. Usar [around](#impacto-entre-fichas-visibles) desde el UUID del origen para comprobar la conexión actual. Si se retira la ficha de origen, deja de aparecer.

**Respuesta 200.** Incluye `schema` 2, `project`, versión actual del catálogo `version`, la consulta original `query`, límite efectivo `limit`, `items` y `more`. Se devuelve una fila por ficha en orden ascendente de UUID. Si hay otra coincidencia visible después del límite, `more` es verdadero. Acotar la selección o aumentar el límite. Sin cursor ni recuento total. Un conjunto vacío describe solo las fuentes visibles con esos filtros en ese momento.

Cada fila incluye UUID, revisión y versión de catálogo de la ficha, título, tipo, fuente y valores actuales. Si hay identidad declarada, incluye `key` y `repository` (null para organización). Si procede de lectura técnica, conserva identificador de lectura, productor, revisión de fuente y fecha de recepción. Si hay ubicación revisada, `location` identifica su campo y evidencia. `declarations` conserva las posiciones originales de los campos de referencia consultados y de las citas del tipo solicitado por `about`, con su literal, modo, repositorio y contexto. Puede incluir otros elementos de un campo donde se buscó una coincidencia. El resultado contiene el filtro y sus valores. Protegerlo y tratarlo como datos.

HTTP 400 indica formato, tipo, condición o campo inválido. HTTP 401 indica credencial ausente o inválida. Una credencial solo de productor no habilita esta lectura. Un fallo de servicio deja la población sin comprobar. La consulta puede recorrer todos los candidatos de los tipos seleccionados en este piloto. El límite controla el número de resultados, no el trabajo de exploración. Medir a escala y aislar por recurso antes de ampliar el acceso. Sin cambios de almacenamiento. Un servicio anterior carece de esta operación.

## Borradores privados y decisión local

El servicio guarda material de diseño que una persona debe revisar. No publica fichas, normas ni hechos y no mueve marcas de integración o lectura. El catálogo conserva sus tipos. Cada operación usa POST con JSON, en el proyecto del proceso. Respuestas correctas con `schema: 2` y `project`. Se mantienen los errores generales del servicio. Un servidor anterior no reconoce estas rutas.

| Ruta | Permiso | Entrada y resultado |
|---|---|---|
| `/v2/drafts` | Cliente o revisión | Recibe el borrador completo. Devuelve solo `id`, también en reenvíos si la cita sigue visible. Si dejó de ser visible, reenviar da 409 incluso para una entrega previa. Consultar el borrador por su clave. |
| `/v2/drafts/list` | Revisión | Recibe `project` y `after`. Usar null al inicio y la última clave después. Devuelve `ids` en orden ascendente, hasta 100, y `more`. Cada página es una lectura independiente. |
| `/v2/drafts/get` | Revisión | Recibe `project` e `id`. Devuelve `draft`, `citation_visible`, `verdict` y `checksum`. |
| `/v2/drafts/review` | Revisión | Recibe `project` y `verdict`. Devuelve el mismo formato de lectura después de decidir. |

El borrador tiene exactamente estos campos. Las longitudes de texto se miden en caracteres.

- `project` hasta 80, `service`, `source` y `revision` hasta 140, `repository` y `origin` hasta 500. Se exige texto imprimible sin espacios sobrantes. El destino previsto puede carecer aún de repositorio físico.
- `profile` y `document` son cadenas con el JSON UTF-8 original, incluidos espacios y saltos de línea. Deben representar objetos no vacíos, sin claves duplicadas, de profundidad máxima 24 desde la raíz y con cadenas internas imprimibles de hasta 4096 caracteres. Todo el cuerpo HTTP, incluido el escape de las cadenas, debe caber en 64 KiB. El adaptador de la práctica verifica por separado la semántica y la identidad declarada en `proposal_id` antes de enviar, al recuperar y antes de revisar. El Brain comprueba el sobre y la igualdad de los bytes. Aceptar el sobre no certifica el formato de una práctica.
- `citation` es null o contiene exactamente `id` (UUID), `revision` (entero desde 2) y `source_sha256` (huella de la fuente UTF-8 de esa ficha). El servidor comprueba la coincidencia con una ficha visible del proyecto. No almacena su contenido en el borrador. El operador acredita la elección, el ámbito y el permiso para conservar la referencia. Al consultar devuelve `citation_visible` verdadero si aún coincide, falso si ya no puede verificarla y null sin cita. El valor falso preserva la identidad histórica sin avalar el contenido ni buscar sustitutos. Una decisión nueva requiere una cita verificable si se declaró una.

El identificador de entrega es la huella de `["draft/1", borrador]`. El identificador de propuesta pertenece al productor. Todas las huellas son SHA-256 hexadecimal minúsculo de 64 caracteres. Para los valores JSON se usa UTF-8 con claves ordenadas, Unicode sin escapar y separadores compactos, como `json.dumps(valor, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()`. El campo `checksum` es la huella del valor de `verdict`. Permite detectar incoherencias accidentales. Un escritor con acceso directo a la base podría recalcularlo.

La decisión vale null mientras esté pendiente. Al registrar exige `draft_id` (clave de entrega), `proposal_id` de esa entrega, `reviewer` (hasta 140), `decision` (`accepted` o `rejected`) y `reason` (hasta 500). Conserva una sola decisión por entrega. Repetirla devuelve el estado actual. Una competidora o una revisión incompatible da 409. La escritura y la comprobación de visibilidad comparten una transacción. Tras perder una respuesta vuelve a leer antes de decidir cómo continuar. El servicio local confía en que el operador acredita la persona y el mandato.

Usar únicamente datos sintéticos sin prompts ni credenciales. Revisar el material antes de enviarlo. Los filtros de nombres y patrones sensibles son parciales. La credencial de revisión da acceso a todos los borradores del proyecto. No hay permisos por recurso, cifrado propio, caducidad automática ni garantía de borrado de copias ya entregadas. El servidor añade dos tablas en el mismo SQLite privado, con fecha de recepción. Cada entrega distinta conserva ambos documentos completos. La base y las copias de seguridad pueden crecer sin límite. Para volver a una versión previa detener el servicio y conservar la base ampliada privada. El lector anterior ignora esas tablas. Evitar escrituras paralelas y no restaurar una copia sobre cambios posteriores.

Prueba local con `python3 -B -m unittest -v test_drafts test_references`. El cliente hermano comprueba la interpretación del documento y el relevo entre procesos en `test_contract_drafts.py`.

## Task planning in process

A trusted practice supplies requirements and offers. The caller supplies task facts, never a catalog or access grant. Each rule requires all its signals. Applicable needs accumulate and one offer must cover each need. Resolve against an already authorized, current snapshot and use the same permission checks before and after delivery. A missing, ambiguous or incomplete match yields no partial packet. The excerpt port returns contiguous original text. The consumer binds citations to the verified revision. This library introduces no network endpoint and does not change existing context reads.

## Practice-driven discovery (in process)

The host supplies trusted practices and signals, and grants access to the scoped root, relationship revisions and neighbor revisions independently. The caller supplies a typed task subject, never a document title. Use discovery_adapter.restricted_discovery twice with the same inputs, passing the first snapshot as expected on the second call. A changed snapshot requires restarting. A denied grant must stop the read.

Each practice has an id, requirements of the form [need, required signals, reason], and reads declaring need, root and type. For one typed edge also declare via and direction (in or out). An optional format distinguishes decision formats. A field selects a declared string on a fact. The private document adapter also supports an exact section. All active needs must resolve uniquely within the authorized view. The result cites each source, practice, catalog version and traversal. Ambiguity or absent coverage yields abstain without partial evidence. No unconfirmed content, implicit expansion, ranking by title, or new HTTP surface.
