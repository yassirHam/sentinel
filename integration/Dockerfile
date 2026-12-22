FROM python:3.12-slim
WORKDIR /job
COPY requirements.txt .
RUN pip install --no-cache-dir torch==2.8.0 torchvision==0.23.0 --index-url https://download.pytorch.org/whl/cpu && pip install --no-cache-dir -r requirements.txt
COPY --from=orion /orion /src/orion
COPY --from=orion /scripts /src/scripts
COPY --from=orion /configs /src/configs
COPY pipeline.py .
RUN mkdir /tracking && chown 10001:10001 /tracking
ENV HOME=/tmp MLFLOW_TRACKING_URI=file:///tracking PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
ENTRYPOINT ["python","pipeline.py","--orion","/src"]
