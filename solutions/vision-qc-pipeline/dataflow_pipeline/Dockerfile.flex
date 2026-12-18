FROM gcr.io/dataflow-templates-base/python312-template-launcher-base:latest

ARG WORKDIR=/template
WORKDIR ${WORKDIR}

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY vision_beam.py .

ENV FLEX_TEMPLATE_PYTHON_PY_FILE="${WORKDIR}/vision_beam.py"
ENV FLEX_TEMPLATE_PYTHON_REQUIREMENTS_FILE="${WORKDIR}/requirements.txt"
