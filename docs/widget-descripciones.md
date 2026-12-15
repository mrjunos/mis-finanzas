# Descripciones del widget: auditoría y actualización

El escritor privado toma el concepto/comercio principalmente de `title`. El
importador guarda en `comments` un detalle del comprobante que puede contener
identificadores. Los campos separados `merchant`, `concept` y `description`
son opcionales y se aprovechan si existen, no son un requisito del esquema
normal. `subcategory` se usa como contexto, no para inventar un comercio.

Las etiquetas de salida son valores canónicos, no fragmentos del texto fuente.
El normalizador permite variantes, tildes, prefijos y referencias conocidos
(ej. `DLO UBER*RIDES` → Uber). No replica nombres de personas, códigos ni
cuentas. Las transferencias a personas se muestran como Transferencia con
motivo si este se reconoce explícitamente. Un `Metro / Bus` se muestra como
Transporte público salvo que el origen diga Metro. Si no hay texto de origen,
se marca Por identificar o se muestra una subcategoría segura si existe; la
auditoría igual lo cuenta como falta de origen. Los nombres de subcategorías
personalizadas no salen al widget sin revisión.

## Auditoría de solo lectura

Desde el checkout de esta rama, con la cuenta autorizada de Google Cloud:

```bash
PYTHONPATH=widget_endpoint python3 widget_endpoint/detail/audit_descriptions.py \
  --project=brewbooks-mvp --month=2026-12
```

`without_origin_description` cuenta gastos elegibles sin texto real en los
campos de origen. `generic_after_fix` también puede incluir orígenes con texto
que no se tradujo a una etiqueta aprobada. No confundirlos. El script proyecta
solo los campos necesarios y devuelve conteos, revisión de subcategorías y
hasta doce filas que necesitan confirmación con fecha, monto y categoría.
Nunca imprime notas, nombres, títulos originales, cuentas, IDs o la URL.

## Actualización sin cambiar la URL

La rama hereda los Dockerfiles que ya normalizan permisos y comprueban las
importaciones como usuario del contenedor sin privilegios. Repite la preparación
de fuentes y pruebas de la guía anterior usando esta rama. En el staging
del lector incluye `detail_reader.py detail.py summary.py`; en el del escritor,
`events.py main.py summary.py detail.py`. Usa identidades, secretos, regiones y
servicios existentes. No vuelvas a crear secretos ni cambies permisos, URL,
reglas de Firestore o conjunto de gastos.

1. Captura ambas revisiones actuales, prepara nuevas revisiones con
   `--no-traffic`, y cambia primero el lector: acepta las etiquetas viejas y
   nuevas. Prueba el mismo enlace sin imprimirlo. Confirma que no hay nuevos
   campos públicos y que la ruta sin clave sigue devolviendo 404.
2. Prueba el nuevo escritor con una etiqueta privada y POST `/reconcile`;
   exige 204. Compara los tres meses, categorías y montos entre ambos
   endpoints; las descripciones son el único cambio en el JSON. Mantén el
   escritor anterior en el tráfico normal hasta validar. Cambia a la nueva
   revisión, retira la etiqueta temporal y confirma que el scheduler y
   Eventarc apuntan al mismo servicio privado.
3. Si algo falla al activar el escritor, vuelve a la revisión privada
   anterior y fuerza una reconciliación con la revisión de detalle previa
   si necesitas recuperar la copia anterior. El lector actualizado puede
   quedarse activo: entiende ambas versiones. No cambies el lector de
   totales. Conserva la revisión original para volver atrás si hace falta.
