# Tutor Inteligente

Tutor de matemáticas para estudiantes de 4° a 6° básico en Chile, centrado en el eje de Números. Es
una aplicación Android en la que Octavio, el tutor, propone ejercicios según el avance de cada niño,
da pistas y explica los errores **sin entregar la respuesta**. El apoderado crea la cuenta y ve el
progreso en un panel.

Proyecto de título. Su diseño parte de tres ideas:

- **La inteligencia artificial nunca corrige.** Las respuestas las revisa un corrector con
  aritmética exacta; el modelo de lenguaje solo reformula pistas y explica errores.
- **Todo funciona sin ella.** Si el modelo no está disponible, el tutor usa sus pistas y mensajes
  propios.
- **Nada que identifique al niño sale del servidor.** Solo se piden un apodo y el curso, y el modelo
  recibe únicamente contenido matemático.

## Carpetas

| Carpeta | Contenido |
|---|---|
| `app/` | Aplicación Android (Expo, React Native, TypeScript) |
| `backend/` | API (Python 3.12, FastAPI, PostgreSQL 16), migraciones, pruebas y datos del banco |
| `prompts/` | Instrucciones para el modelo de lenguaje, versionadas |
| `docs/` y `*.md` de la raíz | Requisitos y diseño |
| `mockups/` | Diseño de las pantallas |

## Levantar el servidor

Necesitas Docker y Python 3.12.

```bash
docker compose up -d                 # PostgreSQL local, en la raíz del proyecto

cd backend
python3.12 -m venv .venv
source .venv/bin/activate            # en Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Pega el último resultado en `JWT_SECRET`, dentro de `backend/.env`: sin un secreto propio, la API no
arranca. Después, prepara la base y arranca:

```bash
alembic upgrade head
python -m tutor.catalogo
python -m tutor.dominio.banco registrar
python -m tutor.dominio.aprobados importar
python -m tutor.dominio.gold cargar --borradores
uvicorn tutor.main:app --host 0.0.0.0 --port 8000
```

`registrar` muestra las plantillas de ejercicios que nadie ha aprobado. La primera vez son todas, y
sin aprobarlas solo hay problemas verbales. Se aprueban una por una:

```bash
python -m tutor.dominio.banco aprobar 5B-OA4-div-resto --revisor "Nombre"
```

Para comprobar que funciona, abre <http://localhost:8000/salud>. La documentación de la API está en
<http://localhost:8000/docs>.

### Variables de `backend/.env`

| Variable | ¿Obligatoria? | Para qué |
|---|---|---|
| `DATABASE_URL` | Sí | La del ejemplo sirve con `docker compose` |
| `JWT_SECRET` | Sí | Firma las sesiones. Cada instalación usa el suyo |
| `OPENAI_API_KEY` | No | Sin ella, el tutor usa sus mensajes propios ([cómo configurarla](docs/configurar_llm.md)) |
| `REPOSICION_MINUTOS` | No | Cada cuánto se completa solo el banco de ejercicios. `0`: a mano |

Las demás, con sus valores por defecto, están en `backend/tutor/config.py`. El archivo `.env` nunca se
sube al repositorio.

## Levantar la app

Necesitas Node 24 y un emulador de Android, o un teléfono con Expo Go.

```bash
cd app
npm install
npx expo start
```

En el emulador no hay nada más que configurar. En un teléfono conectado al mismo wifi, copia
`.env.example` a `.env` y cambia la dirección por la de tu computador.

Para compilar el APK: `eas build -p android --profile preview`. La dirección del servidor que usa está
en `app/eas.json`.

## Pruebas

```bash
cd backend
ruff check . && ruff format --check .
pytest -q                            # necesita PostgreSQL; usa una base aparte, tutor_test

cd ../app
npx tsc --noEmit
npx expo lint
npm test
```

GitHub Actions ejecuta lo mismo en cada cambio. Las pruebas nunca llaman a OpenAI, así que no gastan.

Si cambia el contrato de la API, hay que regenerar los tipos de la app con el servidor encendido:
`npm run api:tipos`.

## Comandos del equipo revisor

Se ejecutan en `backend`, con el entorno activado, y actúan sobre la base de `DATABASE_URL`.

| Comando | Qué hace |
|---|---|
| `python -m tutor.dominio.banco aprobar <plantilla> --revisor "Nombre"` | Aprueba una plantilla y agrega sus ejercicios |
| `python -m tutor.dominio.banco reponer` | Completa el banco, sin usar el modelo de lenguaje |
| `python -m tutor.dominio.revision generar` | Genera problemas verbales (necesita la clave; tiene costo) |
| `python -m tutor.dominio.revision pendientes` | Lista los que esperan revisión |
| `python -m tutor.dominio.revision exportar planilla.yaml` | Los deja en una planilla para revisarlos en lote |
| `python -m tutor.dominio.revision aplicar planilla.yaml` | Aplica las decisiones firmadas |
| `python -m tutor.dominio.aprobados exportar` | Lleva los aprobados al repositorio, para publicarlos |
| `python -m tutor.cuentas restablecer <correo>` | Cambia la contraseña de un apoderado que la olvidó |
| `python -m herramientas.simular_motor` | Repite la calibración con estudiantes simulados |

Ningún problema escrito por el modelo llega a un niño sin que una persona lo apruebe.

## Publicar

`render.yaml` describe el servidor y la base de datos en Render. Las variables secretas se escriben en
su panel. El servidor se publica antes que la app, y los detalles están en
[`docs/diagrama_despliegue.md`](docs/diagrama_despliegue.md).

## Documentos de diseño

| Documento | Tema |
|---|---|
| [`requisitos.md`](requisitos.md) | Requerimientos funcionales y no funcionales |
| [`arquitectura.md`](arquitectura.md) | Componentes y decisiones de arquitectura |
| [`stack_tecnologico.md`](stack_tecnologico.md) | Tecnologías elegidas y descartadas |
| [`modelo_dominio.md`](modelo_dominio.md) | Ejercicios, corrector y verificación |
| [`modelo_estudiante.md`](modelo_estudiante.md) | Motor adaptativo y progreso |
| [`modelo_pedagogico.md`](modelo_pedagogico.md) | Cómo ayuda el tutor |
| [`estrategia_llm.md`](estrategia_llm.md) | Uso, costo y privacidad del modelo de lenguaje |
| [`riesgos.md`](riesgos.md) | Riesgos y mitigaciones |
| [`docs/casos_de_uso.md`](docs/casos_de_uso.md) | Casos de uso |
| [`docs/diagrama_clases.md`](docs/diagrama_clases.md) | Clases |
| [`docs/diagramas_secuencia.md`](docs/diagramas_secuencia.md) | Contrato de la API y flujos |
| [`docs/modelo_base_datos.md`](docs/modelo_base_datos.md) | Tablas y consultas |
| [`docs/configurar_llm.md`](docs/configurar_llm.md) | Clave y modelo de OpenAI |
