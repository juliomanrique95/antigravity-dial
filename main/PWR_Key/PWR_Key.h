#pragma once
#include <stdbool.h>
#include "Display_SPD2010.h"

#define BOOT_KEY_Input_PIN  0
#define PWR_KEY_Input_PIN   6
#define PWR_Control_PIN     7

#define Device_Sleep_Time    10
#define Device_Restart_Time  15
#define Device_Shutdown_Time 20

void Fall_Asleep(void);
void Shutdown(void);
void Restart(void);

void PWR_Init(void);
void PWR_Start_Monitor_Task(void);
void PWR_Loop(void);
bool pwr_key_consume_wake_event(void);
bool pwr_key_is_shutting_down(void);
