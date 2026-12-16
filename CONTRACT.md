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
| POST /v2/links | Ambos. Propone un vínculo con `type`, `origin`, `target` y `source`. Cada extremo es un objeto con `id` y `revision` confirmados. |
| GET /v2/pending | Revisor. Devuelve las propuestas visibles de fichas y vínculos en `items`. |
| POST /v2/review | Revisor. Envía `id`, `revision` y `state`. De pending a confirmed o dismissed. De confirmed a withdrawn. |

Cada POST incluye `version` entera del catálogo observado y un `request_id` único de 1–64 caracteres ASCII (letras, cifras, guion o guion bajo). Reintentar una operación incierta con exactamente la misma clave y datos devuelve el recibo original para ese rol. Consultar de nuevo para conocer el estado vigente. Cada intento aceptado registra rol, clave, fecha y si fue repetido. El recibo no incluye contenido de la ficha. No se registran intentos denegados en esta versión. Una clave reutilizada con datos distintos o una versión obsoleta devuelve 409. Las propuestas y revisiones devuelven id, revision y state. La evidencia declarada se expresa en source (1–300 caracteres con versión o referencia) y no se verifica externamente.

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

## Límites

400 indica datos inválidos, 401 credencial inválida, 403 permiso insuficiente, 404 recurso no visible, 409 conflicto y 503 servicio no disponible. Cuerpo JSON hasta 64 KiB. No se admiten claves duplicadas. Sin paginación en este piloto. La autorización se limita al proyecto y al rol local. El revisor es una capacidad de sesión. No acredita identidad humana. Mantener el servicio en loopback y usar únicamente datos de prueba. Hacer copia con el servicio detenido antes de abrir una base anterior. La extensión añade tablas sin editar el historial v1. Al volver al lector v1 el vocabulario queda fuera de su cobertura. Conservar la base ampliada para recuperar v2.
