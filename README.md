# Agentic SDLC · Servicio de memoria

Servicio local HTTP con SQLite para proyectos pequeños. Conserva el texto recibido y un historial de estados por UUID. El contenido original es inmutable desde la API. Para corregirlo, retira o descarta y crea otra propuesta. La revisión identifica el estado, no una edición del cuerpo.

## Contrato JSON v1

Todas las llamadas requieren Authorization Bearer. La respuesta incluye schema 1 y project. Se rota el acceso en cada arranque. El enlace de revisión es una credencial con capacidad para decidir, no una prueba de identidad. El permiso de cliente solo permite consultar confirmadas y proponer. No se conectan modelos ni se crean normas.

| Operación | Entrada | Resultado |
|---|---|---|
| POST /v1/decisions | title, body, source, kind (MD, ADR o PDR) | id, revision 1, state pending |
| GET /v1/decisions?q=texto | state confirmed por defecto o pending para revisión | items con contenido, origen, estado y revisión |
| POST /v1/review | id, revision, state | Solo revisión local. pending pasa a confirmed o dismissed. confirmed puede pasar a withdrawn. Una transición inválida o desactualizada devuelve 409. |

En propuestas v1 se admite un `request_id` opcional con el formato de v2. Usar una clave nueva por intención y repetirla solo con el mismo contenido y canal en esta base. El recibo se guarda en la misma transacción. Al repetir, se devuelve la identidad original con `replayed: true` y estado inicial, incluso si la propuesta ya fue revisada. Consultar el estado actual por separado. Otro cuerpo con la misma clave produce 409. Sin clave cada envío crea una identidad. Conciliar manualmente si se perdió la clave o el servidor es antiguo. No deduplicar por título.

Pruebas de almacenamiento y transiciones con `python3 -m unittest -v` desde este repositorio. La búsqueda recorre las filas actuales. No hay paginación ni detección de equivalencia entre propuestas. Si se interrumpe un envío, comprueba la bandeja antes de repetirlo.

## Catálogo y vínculos · v2

[Contrato, límites y ejemplos JSON](CONTRACT.md). El catálogo se publica desde la web de revisión. Una decisión confirmada de v1 se puede usar como extremo sin copiar su cuerpo. Las altas de fichas y vínculos pasan por una revisión independiente. Las consultas de v1 siguen limitadas a decisiones.

Instala las dependencias del servicio antes de arrancarlo. Ejecuta `python3 -B -m unittest -v` desde este repositorio para probar el almacenamiento y los ejemplos del contrato. Usa una base desechable o una copia sin datos sensibles. Mantén una copia de seguridad con el servidor detenido antes de abrir datos previos.

## Probar el recorrido completo

Prototipo para un único usuario local de confianza. Usa Python 3.11 o posterior en Linux o macOS. La terminal usa la biblioteca estándar. El servicio utiliza jsonschema en un entorno virtual. Desde un directorio de trabajo nuevo, deja estos tres repositorios como hermanos. Los comandos usan las ramas de prueba. Tras su integración se puede omitir la opción de rama en los tres repositorios.

```sh
git clone --branch codex/catalogo-v2 https://github.com/ivan-llorente/agentic-sdlc.git
git clone --branch codex/catalogo-v2 https://github.com/ivan-llorente/agentic-sdlc-brain.git
git clone --branch codex/catalogo-v2 https://github.com/ivan-llorente/agentic-sdlc-ui.git
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r agentic-sdlc-brain/requirements.txt
python3 agentic-sdlc-brain/server.py --project laboratorio --data ./datos-lab
```

Abre en tu navegador local la URL privada impresa por el servicio. Solo se escucha en 127.0.0.1. Usa «Nueva propuesta» en la web o ejecuta este ejemplo ficticio en otra terminal desde el mismo directorio padre.

```sh
python3 agentic-sdlc/recall.py --data ./datos-lab propose --title 'Conservar referencia' --body 'El importador Norte la usa hasta migrar a v2.' --source 'Contrato CSV v1 §3'
python3 agentic-sdlc/recall.py --data ./datos-lab find referencia
```

La primera consulta devuelve una lista vacía. En «Por revisar», actualiza, lee la propuesta y confirma. Repite la consulta desde otra terminal. Reinicia el servidor con el mismo directorio y repite. Para retirar el registro usa «Confirmadas» y «Retirar». La consulta siguiente debe quedar vacía. Al reiniciar cambia la URL de revisión.

Usa un directorio privado nuevo por proyecto fuera de los repositorios. No compartas la URL, el historial de consola, la base ni client.json. Las credenciales de sesión son locales. No hay aislamiento frente a otros procesos con tu cuenta, acreditación individual, cifrado en disco ni autorización empresarial. No expongas el puerto ni uses datos sensibles. Retirar excluye de consultas futuras y conserva el historial local. No borra copias ya leídas. Confirmar una decisión no crea una norma.

## Demostración local con un traslado pendiente

Con las dependencias instaladas y el portal hermano actualizado, ejecuta desde la carpeta del servicio:

```sh
python3 -B demo.py
```

Abre la URL privada impresa y elige **Conocimiento**. Compara a.txt y b.txt, revisa la fuente y elige confirmar o descartar. Comprueba el historial de ubicación y el acuerdo «Conservar referencia». Los antecedentes ficticios se preparan en una base temporal independiente. El traslado queda pendiente de tu decisión. Ctrl+C detiene el servicio y descarta el ensayo.

Las reglas de identidad y tiempo están en `identity_domain.py`. Los casos de uso en `identity_application.py` dependen del puerto Locations. `locations.py` traduce entre ese puerto y SQLite, dentro de la transacción del servicio. Ejecuta `python3 -B -m unittest test_identity` para probar las reglas sin servidor.

Con el catálogo actualizado, la [lectura por clave declarada](CONTRACT.md#consultar-por-clave-declarada) permite consultar una ficha sin conocer su UUID. Para crear o ampliar estos tipos usa el contrato de revisión de la API. El formulario actual no edita la declaración de identidad.

[Origen, cardinalidad y referencias](CONTRACT.md#origen-cardinalidad-y-referencias) incluye un catálogo de ejemplo con un inventario único por repositorio y varias rutas. Publicar las declaraciones ampliadas requiere un escritor actualizado. El productor puede enviar [referencias de una lectura técnica](CONTRACT.md#referencias-de-una-lectura-técnica) que se resolverán al consultarlas.

El [contrato de lotes](CONTRACT.md#lotes-de-propuestas) permite proponer varias fichas de un ámbito con una sola intención. La persona responsable revisa cada una desde el portal actualizado. Antes del primer lote, comprobar el procedimiento de retorno de versión.

Si una práctica confirma que una ficha dejó de existir, puede [proponer su retirada por clave](CONTRACT.md#proponer-una-retirada-por-clave). La ficha permanece visible hasta la decisión humana. Ejecuta `python3 -B -m unittest test_withdrawals` para comprobar los límites de la retirada.

Las [lecturas técnicas completas](CONTRACT.md#lecturas-técnicas-completas) requieren un permiso explícito por productor, repositorio, tipo y manifiesto revisado. En el portal de revisión aparecen junto con la última integración conocida. Una lectura vacía y un fallo de lectura tienen efectos distintos. Antes de probar el envío, consultar los límites de autorización local, el respaldo y la vuelta a la versión anterior.

Para rastrear consumidores indirectos, [consultar impacto](CONTRACT.md#impacto-entre-fichas-visibles) por UUID en uno, dos o tres saltos. Una ficha única en la respuesta solo indica que no se alcanzó otra ficha con esa consulta. Comprobar también las referencias pendientes, ambiguas y de trabajo.

### Selección por campos

Con `capabilities.find` usa [POST /v2/find](CONTRACT.md#selección-estructurada-de-fichas) para localizar fichas por tipo, repositorio, propiedades y referencias declaradas. Comprueba después el destino con `around`. Si `more` es verdadero queda parte de la población por leer.
