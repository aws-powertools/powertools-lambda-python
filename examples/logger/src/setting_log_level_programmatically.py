from aws_lambda_powertools import Logger

logger = Logger(sampling_rate=0.0)

# print default log level
print(logger.log_level)  # returns 20 (INFO)

# Setting programmatic log level
logger.setLevel("WARNING")

# print new log level
print(logger.log_level)  # returns 30 (WARNING)

# The configured level is restored after sampling is refreshed
logger.refresh_sample_rate_calculation()
print(logger.log_level)  # returns 30 (WARNING)
