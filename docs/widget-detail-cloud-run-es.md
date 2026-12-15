# Desplegar el detalle del widget en Cloud Run

Esta guía parte de la rama que ya contiene el código. No hace falta editar ni volver a desplegar el widget de totales. Pega cada bloque por separado y detente si un comando falla. Usa **Cloud Shell** con la cuenta personal que administra el proyecto, si la política de tu computador de trabajo lo permite. No uses una cuenta corporativa para conceder acceso a las finanzas personales. No actives xtrace (set -x) ni compartas la consola durante la prueba.

## 1. Preparar el código y confirmar el proyecto

```bash
set -e
git clone --depth 1 --branch apolo/monthly-widget-detail \
  https://github.com/mrjunos/mis-finanzas.git mf-widget-detail
cd mf-widget-detail
PROJECT=brewbooks-mvp
REGION=us-central1
BUCKET=mf-widget-summary-495427564009-uscentral1
WRITER=mf-widget-event-refresh
READER=mf-widget-detail
SECRET=mf-widget-detail-route
READER_SA="mf-widget-detail@$PROJECT.iam.gserviceaccount.com"

gcloud auth list --filter=status:ACTIVE
gcloud projects describe "$PROJECT" --format='value(projectId)'
gcloud run services describe "$WRITER" --project="$PROJECT" --region="$REGION" \
  --format='yaml(status.traffic,spec.template.spec.serviceAccountName)'
OLD_WRITER_REV=$(gcloud run services describe "$WRITER" \
  --project="$PROJECT" --region="$REGION" --format='value(status.traffic[0].revisionName)')
WRITER_SA=$(gcloud run services describe "$WRITER" \
  --project="$PROJECT" --region="$REGION" --format='value(spec.template.spec.serviceAccountName)')
test -n "$OLD_WRITER_REV" && test -n "$WRITER_SA"

umask 077
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"; unset TOKEN LINK ID_TOKEN' EXIT
mkdir "$TMP/writer" "$TMP/reader"
cp widget_endpoint/events/{Dockerfile,requirements.txt,events.py} "$TMP/writer/"
cp widget_endpoint/refresh/main.py widget_endpoint/summary.py \
  widget_endpoint/detail/{detail.py,detail_reader.py,test_detail.py} "$TMP/writer/"
cp widget_endpoint/summary.py widget_endpoint/detail/{Dockerfile,detail.py,detail_reader.py} "$TMP/reader/"
cp widget_endpoint/public/requirements.txt "$TMP/reader/"
(cd "$TMP/writer" && python3 -m unittest -v test_detail)
```

Si el escritor tiene el tráfico repartido entre revisiones, conserva esa distribución para poder restaurarla en vez de usar solo OLD_WRITER_REV.

## 2. Dar permisos solo al archivo de detalle

El **escritor** privado ya consulta Firestore. Solo se le agrega permiso para actualizar un segundo archivo. El **lector** nuevo no recibe acceso a Firestore, no escribe y no puede listar el bucket: el permiso de lectura se condiciona al archivo exacto.

```bash
gcloud iam service-accounts create mf-widget-detail --project="$PROJECT" \
  --display-name="Widget detail reader"
RULE="expression=resource.name == 'projects/_/buckets/$BUCKET/objects/monthly-details-v1.json',title=widget_detail_object"
gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" --project="$PROJECT" \
  --member="serviceAccount:$WRITER_SA" --role=roles/storage.objectUser --condition="$RULE"
gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" --project="$PROJECT" \
  --member="serviceAccount:$READER_SA" --role=roles/storage.objectViewer --condition="$RULE"
```

Si la cuenta ya existe, verifica que no tenga otros permisos antes de reutilizarla. Si el bucket rechaza la condición o una política de la organización bloquea el cambio, no reemplaces estos permisos por acceso al bucket completo ni cambies las reglas de Firebase. [IAM condicional de Cloud Storage](https://docs.cloud.google.com/storage/docs/access-control/using-iam-permissions).

## 3. Actualizar el escritor privado y preparar el secreto

Una **revisión** es una versión desplegada. Primero se compila sin tráfico. Cuando esté lista, la activas y le pides que genere el detalle sin esperar al siguiente evento. Eventarc y el respaldo por hora siguen operando como antes.

```bash
gcloud run deploy "$WRITER" --project="$PROJECT" --region="$REGION" \
  --source="$TMP/writer" --update-env-vars=WIDGET_DETAIL_ENABLED=1 --no-traffic
NEW_WRITER_REV=$(gcloud run services describe "$WRITER" --project="$PROJECT" \
  --region="$REGION" --format='value(status.latestReadyRevisionName)')
test -n "$NEW_WRITER_REV" && test "$NEW_WRITER_REV" != "$OLD_WRITER_REV"
gcloud run services update-traffic "$WRITER" --project="$PROJECT" --region="$REGION" \
  --to-revisions="$NEW_WRITER_REV=100"
WRITER_URL=$(gcloud run services describe "$WRITER" --project="$PROJECT" \
  --region="$REGION" --format='value(status.url)')
curl --fail --silent --show-error -X POST \
  -H "Authorization: Bearer $(gcloud auth print-identity-token)" "$WRITER_URL/reconcile"
gcloud storage objects describe "gs://$BUCKET/monthly-details-v1.json" \
  --project="$PROJECT" --format='value(update_time)'
```

Si la reconciliación falla, no sigas. El rollback está al final. Si se trata del primer despliegue, este bloque crea una clave diferente de la del resumen, sin imprimirla. Si el secreto ya existe, no lo vuelvas a crear: verifica qué versión está desplegada o haz una rotación deliberada en vez de reusar una versión desconocida.

```bash
TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
printf '%s' "$TOKEN" | gcloud secrets create "$SECRET" --project="$PROJECT" \
  --replication-policy=automatic --data-file=-
gcloud secrets add-iam-policy-binding "$SECRET" --project="$PROJECT" \
  --member="serviceAccount:$READER_SA" --role=roles/secretmanager.secretAccessor
```

## 4. Desplegar el lector todavía privado y probar

```bash
gcloud run deploy "$READER" --project="$PROJECT" --region="$REGION" \
  --source="$TMP/reader" --service-account="$READER_SA" \
  --set-env-vars="WIDGET_BUCKET=$BUCKET" \
  --set-secrets="WIDGET_DETAIL_TOKEN=$SECRET:1" \
  --min-instances=0 --max-instances=2 --no-allow-unauthenticated

BASE=$(gcloud run services describe "$READER" --project="$PROJECT" \
  --region="$REGION" --format='value(status.url)')
ID_TOKEN=$(gcloud auth print-identity-token)
gcloud storage cp "gs://$BUCKET/monthly-summary-v1.json" "$TMP/totals.json" --project="$PROJECT"
python3 -c 'import json,sys; print(*(m["month"] for m in json.load(open(sys.argv[1]))["months"]), sep="\n")' \
  "$TMP/totals.json" >"$TMP/months"
while IFS= read -r month; do
  curl --fail --silent --show-error -H "Authorization: Bearer $ID_TOKEN" \
    "$BASE/widget/$TOKEN/detalle?month=$month" >"$TMP/$month.json"
done <"$TMP/months"
export TMP
python3 - <<'PY'
import json, os
from decimal import Decimal
from pathlib import Path
folder = Path(os.environ["TMP"])
def load(name):
    return json.loads((folder / name).read_text(), parse_float=Decimal)
for summary in load("totals.json")["months"]:
    month = summary["month"]
    detail = load(month + ".json")
    assert set(detail) == {"month", "currency", "categories"}
    assert detail["currency"] == "COP" and detail["month"] == month
    groups = {}
    for cat in detail["categories"]:
        assert set(cat) == {"name", "total", "expenses"}
        assert cat["name"] not in groups
        groups[cat["name"]] = cat["total"]
        assert cat["total"] == sum(x["amount"] for x in cat["expenses"])
        dates = [x["date"] for x in cat["expenses"]]
        assert dates == sorted(dates, reverse=True)
        for row in cat["expenses"]:
            assert set(row) == {"date", "amount", "description"}
            assert row["date"].startswith(month + "-")
    assert groups == summary["categories"]
print("Tres meses verificados: mismos totales y solo campos permitidos.")
PY
MONTH=$(head -1 "$TMP/months")
LINK="$BASE/widget/$TOKEN/detalle?month=$MONTH"
status() { curl --silent --show-error --output /dev/null --write-out '%{http_code}' "$@"; }
test "$(status -H "Authorization: Bearer $ID_TOKEN" "$BASE/widget/AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/detalle?month=$MONTH")" = 404
test "$(status -H "Authorization: Bearer $ID_TOKEN" "$BASE/widget/$TOKEN/detalle?month=2020-01")" = 404
test "$(status -X POST -H "Authorization: Bearer $ID_TOKEN" "$LINK")" = 405
```

Si entra un gasto justo durante la prueba, vuelve a descargar el resumen y los detalles antes de investigar una diferencia. Si persiste o falla una prueba, no habilites acceso sin login. [Cómo probar servicios privados](https://docs.cloud.google.com/run/docs/authenticating/developers) · [Secretos en Cloud Run](https://docs.cloud.google.com/run/docs/configuring/services/secrets).

## 5. Activar solo el lector y pegar la URL

Una vez probada la respuesta, concede a allUsers la invocación **solo** sobre el lector nuevo; Firestore, el bucket y el escritor no se hacen públicos. La **URL completa** es la llave del detalle y puede aparecer en registros privados de solicitudes. No la pegues en GitHub, capturas, analítica ni chats compartidos.

```bash
gcloud run services add-iam-policy-binding "$READER" --project="$PROJECT" \
  --region="$REGION" --member=allUsers --role=roles/run.invoker
test "$(status "$LINK")" = 200
test "$(status "$BASE/widget/AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/detalle?month=$MONTH")" = 404
test "$(status -X POST "$LINK")" = 405
curl --fail --silent --show-error --head "$LINK" | grep -i '^cache-control:.*no-store'
# Solo en tu terminal privada, cuando estés listo para pegarla:
printf '%s\n' "$LINK"
```

Conserva la URL original para los totales. Configura la nueva para cuando abres una categoría y cambia solo el valor de month al mes seleccionado. La respuesta tiene categories[].name, total y expenses[]; muestra las filas de la categoría que tocaste. [Acceso sin login en Cloud Run](https://docs.cloud.google.com/run/docs/authenticating/public).

## Apagar o revertir

Si quieres cortar el enlace, quita invocación anónima al **lector**. Si además necesitas volver al escritor anterior, restaura su revisión; haz ambos pasos si el lector no debe mostrar una copia vieja. Ninguno requiere tocar el widget de totales.

```bash
gcloud run services remove-iam-policy-binding "$READER" --project="$PROJECT" \
  --region="$REGION" --member=allUsers --role=roles/run.invoker
# Solo si el escritor actualizado necesita rollback:
gcloud run services update-traffic "$WRITER" --project="$PROJECT" --region="$REGION" \
  --to-revisions="$OLD_WRITER_REV=100"
```

Para rotar sin apagarlo indefinidamente: crea una nueva versión del secreto, despliega el lector fijando esa versión, dirige todo el tráfico a la nueva revisión y verifica que la URL vieja dé 404. No cambies el secreto ni la ruta de totales.
