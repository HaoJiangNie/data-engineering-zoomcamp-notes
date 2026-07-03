import pandas as pd
from sqlalchemy import create_engine

engine = create_engine("postgresql+psycopg://root:root@localhost:5432/ny_taxi")

url = "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv"

df_zones = pd.read_csv(url)

df_zones.to_sql(
    name="zones",
    con=engine,
    if_exists="replace",
    index=False
)