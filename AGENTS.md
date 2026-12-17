# Historias de implementación

Antes de programar, recupera la especificación vigente del PM. Identifica actor, resultado, lenguaje de dominio, límites, invariantes, ejemplos de éxito y fallo, y exclusiones. Si cambia la interfaz, el PM reúne varias propuestas UX independientes, elige y entrega la captura del diseño y sus especificaciones. Si la elección requiere una decisión de producto pendiente, consulta al responsable. Mantén fuera de este repositorio material privado.

Aplica diseño guiado por el dominio (DDD) y Clean Architecture en implementación y revisión. El dominio conserva las reglas y se prueba aislado. Los casos de uso dependen de puertos internos. Los adaptadores traducen contratos externos. Las dependencias apuntan hacia dentro. No copies una decisión de dominio en el cliente ni en la interfaz.

Al final de cada historia, incluso sin cambios de contrato, solicita revisión del guardián de Arquitectura sobre el código final, las pruebas y los ejemplos del PM. Contrasta también los antecedentes de diseño autorizados. Registra en el espacio de planificación la revisión evaluada, hallazgos, pruebas y límites. Sin dictamen, o con bloqueos, mantén la historia abierta. Repite la revisión después de corregir. La aceptación del producto es independiente.
