FROM public.ecr.aws/lambda/python:3.12
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY casewatch ${LAMBDA_TASK_ROOT}/casewatch
# Command is set per function in template.yaml
